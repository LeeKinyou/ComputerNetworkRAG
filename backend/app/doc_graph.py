"""文档知识图谱抽取：把上传文档的切片交给 LLM 抽成知识点与关系。

设计取舍：
- 抽取失败不影响上传主链路：返回 status 说明，文档照常可检索；
- `normalize_extraction` 是纯函数，负责清洗、去重、裁剪与关系对齐，单测直接覆盖；
- 落库前先清空该文档的旧图谱，重复抽取幂等；
- 抽出的节点写入独立的 `document_concepts` / `document_concept_edges` 两张表，
  与课程预置的 `concepts` 分表，图谱接口合并展示，练习与学情统计不被污染。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Chunk, Document, DocumentConcept, DocumentConceptEdge
from app.util import new_id, utcnow

logger = logging.getLogger("cnrag.doc_graph")

MAX_CONCEPTS = 12
MAX_RELATIONS = 24
MAX_NAME_CHARS = 24
MAX_DESC_CHARS = 120
MAX_GROUP_CHARS = 16
MAX_PROMPT_CHARS = 20000
BATCH_CHARS = 12000
MAX_BATCHES = 4
LLM_TIMEOUT_SECONDS = 45
EXTRACT_TIMEOUT_SECONDS = 90
RELATION_KINDS = {"prerequisite", "contains", "related"}
NODE_KINDS = {"module", "topic", "concept"}
DEFAULT_GROUP = "核心知识点"
DEFAULT_NODE_KIND = "concept"

PROMPT_TEMPLATE = """你是教学知识图谱构建助手。下面是一份教学相关文档《{title}》的内容（按页/段切分）。请先理解文档结构，再统一抽取为“模块 / 主题 / 知识点”角色下的节点与关系。

要求：
1. 只输出一个 JSON 对象，不要任何解释或 Markdown 代码块，结构为：
{{"title":"文档主题名（不超过20字）","concepts":[{{"name":"节点名称（不超过16字）","node_kind":"topic|concept","group":"所属模块（2-8字）","description":"一句话说明（不超过80字）"}}],"relations":[{{"source":"节点A","target":"节点B","kind":"contains|prerequisite|related"}}]}}
2. node_kind 必须按节点的实际含义判断：
- concept：文档中真正展开讲解、定义或作为学习目标的知识、原理、方法、协议、算法、概念等，如“TCP 三次握手”“滑动窗口”。
- topic：用来组织内容的主题、条目、章节要点、培养要求、课程体系说明等结构性内容，本身不是一个可教授的知识点，如培养方案里的“培养目标”“毕业要求”“学分学位要求”“课程体系结构”。
- 如果文档只是提及某个术语（例如在培养要求里提到“复杂工程问题”“计算思维”），但没有对它本身展开讲解，也必须标 topic，或并入所属条目，不要标 concept。
- 模块统一用 group 表达，不要单独输出 module 节点；group 按内容归入 2-5 个语义模块，名称为 2-8 个字，同一模块的 group 名称必须完全一致。
3. 按文档自身的目录、标题和语义完整性抽取，节点数量控制在 6-10 个主题级节点；一个节点只表达一个完整主题。不要把同一列表里的每个子项都拆成独立节点：例如 11 条毕业要求合并为一个“毕业要求”节点并在描述里概括，课程列表也不必逐门课程拆成节点，除非它就是文档重点讲解的核心概念。
4. 不要按文档类型一刀切：同一份文档可以同时有 topic 和 concept，只有真正可学习、可考查的知识才标 concept。
5. 节点名称必须互不重复且尽量简短；关系中的名称必须与 concepts 中的 name 完全一致。
6. 关系方向：contains 表示 A 包含、组成或支撑 B；prerequisite 表示学 B 之前需要先学 A（仅用于概念之间真实的学习先后）；related 表示相关。只输出文档能明确支持的关系，最多 14 条。

文档内容：
{content}"""


def normalize_node_kind(value: Any, default: str = DEFAULT_NODE_KIND) -> str:
    """把模型/历史数据里的节点角色收敛到 module / topic / concept。"""
    kind = _clean(value).lower()
    if kind in NODE_KINDS:
        return kind
    return default if default in NODE_KINDS else DEFAULT_NODE_KIND


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def concept_key(name: str) -> str:
    """名称归一化键：去空白与常见中英文标点，统一小写，用于去重与关系对齐。"""
    return re.sub(r"[\s，。、；：？！（）()《》「」【】·,.;:!?\"'“”‘’_\-/\\]+", "", (name or "")).lower()


def _parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.MULTILINE)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("模型输出里没有 JSON 对象")
    payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise TypeError("模型输出不是 JSON 对象")
    return payload


def normalize_extraction(payload: dict) -> tuple[str, list[dict], list[dict]]:
    """把模型原始 JSON 清洗成可落库的结构：节点去重/截断，关系必须指向已保留节点。"""
    topic = _clean(payload.get("title"))[:40]
    raw_concepts = payload.get("concepts") if isinstance(payload.get("concepts"), list) else []

    concepts: list[dict] = []
    by_key: dict[str, dict] = {}
    for item in raw_concepts:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name")).strip("：:。.,，；;、 ")
        if not name:
            continue
        name = name[:MAX_NAME_CHARS]
        key = concept_key(name)
        if not key or key in by_key:
            continue
        description = _clean(item.get("description"))[:MAX_DESC_CHARS]
        group = _clean(item.get("group")).strip("：:。.,，；;、 ")[:MAX_GROUP_CHARS] or DEFAULT_GROUP
        node_kind = normalize_node_kind(item.get("node_kind") or item.get("kind"))
        entry = {
            "name": name,
            "key": key,
            "node_kind": node_kind,
            "group": group,
            "description": description,
            "chunk_id": None,
            "page": None,
        }
        by_key[key] = entry
        concepts.append(entry)
        if len(concepts) >= MAX_CONCEPTS:
            break

    relations: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    raw_relations = payload.get("relations") if isinstance(payload.get("relations"), list) else []
    for item in raw_relations:
        if not isinstance(item, dict):
            continue
        source_key = concept_key(_clean(item.get("source")))
        target_key = concept_key(_clean(item.get("target")))
        if source_key not in by_key or target_key not in by_key or source_key == target_key:
            continue
        kind = _clean(item.get("kind")).lower()
        if kind not in RELATION_KINDS:
            kind = "related"
        marker = (source_key, target_key, kind)
        if marker in seen:
            continue
        seen.add(marker)
        relations.append({"source_key": source_key, "target_key": target_key, "kind": kind})
        if len(relations) >= MAX_RELATIONS:
            break

    return topic, concepts, relations


def build_batches(chunks: list[tuple[int | None, str]]) -> list[str]:
    """短文档整篇一次送模型；长文档按切片顺序分批，最多 4 批，避免上下文过长。"""

    def render(items: list[tuple[int | None, str]]) -> str:
        return "\n\n".join(
            f"[第{page}页] {text}" if page is not None else text for page, text in items
        )

    total = sum(len(text or "") for _, text in chunks)
    if total <= MAX_PROMPT_CHARS:
        return [render(chunks)]

    batches: list[list[tuple[int | None, str]]] = []
    current: list[tuple[int | None, str]] = []
    size = 0
    for page, text in chunks:
        text = text or ""
        if current and size + len(text) > BATCH_CHARS:
            batches.append(current)
            if len(batches) >= MAX_BATCHES:
                current = []
                break
            current = []
            size = 0
        current.append((page, text))
        size += len(text)
    if current and len(batches) < MAX_BATCHES:
        batches.append(current)
    return [render(batch) for batch in batches]


def _with_section(text: str, section_path: list | None) -> str:
    """切片正文前拼上章节路径：只出现在标题里的知识点也能被抽到并定位。"""
    path = " / ".join(str(part) for part in (section_path or []) if str(part).strip())
    return f"[章节] {path}\n{text}" if path else (text or "")


def locate_chunks(
    concepts: list[dict], chunks: list[tuple[str, int | None, str]]
) -> None:
    """给每个知识点标出第一次出现的切片与页码，供图谱详情里的「原文出处」使用。"""
    compacted = [(chunk_id, page, concept_key(text)) for chunk_id, page, text in chunks]
    for concept in concepts:
        needle = concept["key"]
        concept["chunk_id"] = None
        concept["page"] = None
        if not needle:
            continue
        for chunk_id, page, text in compacted:
            if needle in text:
                concept["chunk_id"] = chunk_id
                concept["page"] = page
                break


async def _call_llm(prompt: str) -> str:
    """与问答/批改共用一套 LLM 配置；单测通过 monkeypatch 覆盖。"""
    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        temperature=0,
        timeout=LLM_TIMEOUT_SECONDS,
    )
    result = await model.ainvoke(prompt)
    return str(result.content)


async def extract_payload(
    title: str, chunks: list[tuple[int | None, str]]
) -> tuple[str, list[dict], list[dict]]:
    """调用模型并从所有批次结果里合并出 topic / concepts / relations。"""
    batches = build_batches(chunks)
    prompts = [PROMPT_TEMPLATE.format(title=title or "未命名文档", content=batch) for batch in batches]
    results = await asyncio.gather(*(_call_llm(prompt) for prompt in prompts), return_exceptions=True)

    topics: list[str] = []
    batch_outputs: list[tuple[list[dict], list[dict]]] = []
    failures = 0
    for result in results:
        if isinstance(result, Exception):
            failures += 1
            logger.warning("文档图谱抽取批次失败：%s", result)
            continue
        try:
            topic, concepts, relations = normalize_extraction(_parse_json(str(result)))
        except Exception as exc:  # noqa: BLE001
            failures += 1
            logger.warning("文档图谱结果解析失败：%s", exc)
            continue
        if topic:
            topics.append(topic)
        batch_outputs.append((concepts, relations))

    if failures == len(prompts):
        raise RuntimeError("所有抽取批次均失败")

    # 长文档按批次均分节点配额，再回填剩余名额，避免第一批占满 30 个上限导致后半文档丢失
    merged_concepts: list[dict] = []
    by_key: dict[str, dict] = {}
    if batch_outputs:
        per_batch_quota = max(4, MAX_CONCEPTS // len(batch_outputs))
        for concepts, _ in batch_outputs:
            added = 0
            for concept in concepts:
                if added >= per_batch_quota or len(merged_concepts) >= MAX_CONCEPTS:
                    break
                if concept["key"] in by_key:
                    continue
                by_key[concept["key"]] = concept
                merged_concepts.append(concept)
                added += 1
        for concepts, _ in batch_outputs:
            for concept in concepts:
                if len(merged_concepts) >= MAX_CONCEPTS:
                    break
                if concept["key"] in by_key:
                    continue
                by_key[concept["key"]] = concept
                merged_concepts.append(concept)

    merged_relations: list[dict] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for _, relations in batch_outputs:
        for relation in relations:
            if relation["source_key"] not in by_key or relation["target_key"] not in by_key:
                continue
            marker = (relation["source_key"], relation["target_key"], relation["kind"])
            if marker in seen_edges or len(merged_relations) >= MAX_RELATIONS:
                continue
            seen_edges.add(marker)
            merged_relations.append(relation)

    valid_keys = {concept["key"] for concept in merged_concepts}
    merged_relations = [
        relation
        for relation in merged_relations
        if relation["source_key"] in valid_keys and relation["target_key"] in valid_keys
    ]
    return (topics[0] if topics else ""), merged_concepts, merged_relations


async def clear_document_graph(session: AsyncSession, document_id: str) -> None:
    await session.execute(
        delete(DocumentConceptEdge).where(DocumentConceptEdge.document_id == document_id)
    )
    await session.execute(delete(DocumentConcept).where(DocumentConcept.document_id == document_id))


async def replace_document_graph(
    session: AsyncSession,
    document: Document,
    topic: str,
    concepts: list[dict],
    relations: list[dict],
) -> None:
    """整份替换该文档的图谱节点与边；调用方保证 concepts 非空。"""
    await clear_document_graph(session, document.id)
    now = utcnow()
    rows: dict[str, DocumentConcept] = {}
    for index, concept in enumerate(concepts):
        row = DocumentConcept(
            id=new_id(),
            course_id=document.course_id,
            document_id=document.id,
            name=concept["name"],
            node_kind=concept.get("node_kind") or DEFAULT_NODE_KIND,
            group_name=concept.get("group") or DEFAULT_GROUP,
            description=concept.get("description") or "",
            chunk_id=concept.get("chunk_id"),
            page=concept.get("page"),
            sort_order=index,
            created_at=now,
        )
        session.add(row)
        rows[concept["key"]] = row
    await session.flush()  # 新节点先落库，边才能引用
    for relation in relations:
        source = rows.get(relation["source_key"])
        target = rows.get(relation["target_key"])
        if source is None or target is None or source.id == target.id:
            continue
        session.add(
            DocumentConceptEdge(
                id=new_id(),
                course_id=document.course_id,
                document_id=document.id,
                source_id=source.id,
                target_id=target.id,
                kind=relation["kind"],
            )
        )
    if topic:
        document.graph_topic = topic[:120]
    await session.commit()


async def _save_graph_status(
    session: AsyncSession, document: Document, status: str, error: str = ""
) -> None:
    document.graph_status = status
    document.graph_error = (error or "")[:200]
    await session.commit()


async def extract_document_graph(session: AsyncSession, document: Document) -> dict:
    """上传后/手动重抽的统一入口；任何异常都收敛为状态字典，不向上抛。"""
    if not settings.llm_ready:
        msg = "未配置大模型，无法抽取知识图谱"
        await _save_graph_status(session, document, "unavailable", msg)
        return {
            "status": "unavailable",
            "nodes": 0,
            "relations": 0,
            "message": msg,
        }
    chunks = (
        await session.execute(
            select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
        )
    ).scalars().all()
    if not chunks:
        msg = "文档没有可用的分块"
        await _save_graph_status(session, document, "empty", msg)
        return {"status": "empty", "nodes": 0, "relations": 0, "message": msg}

    try:
        topic, concepts, relations = await asyncio.wait_for(
            extract_payload(
                document.graph_topic or document.title,
                [(chunk.page, _with_section(chunk.text, chunk.section_path)) for chunk in chunks],
            ),
            timeout=EXTRACT_TIMEOUT_SECONDS,
        )
        if not concepts:
            msg = "文档中没有抽取到可用节点"
            await _save_graph_status(session, document, "empty", msg)
            return {
                "status": "empty",
                "nodes": 0,
                "relations": 0,
                "message": msg,
            }
        locate_chunks(
            concepts,
            [
                (chunk.id, chunk.page, _with_section(chunk.text, chunk.section_path))
                for chunk in chunks
            ],
        )
        document.graph_status = "ready"
        document.graph_error = ""
        await replace_document_graph(session, document, topic, concepts, relations)
        return {
            "status": "ready",
            "nodes": len(concepts),
            "relations": len(relations),
            "topic": topic or document.title,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("文档图谱抽取失败 document=%s: %s", document.id, exc)
        msg = f"知识图谱抽取失败：{type(exc).__name__}: {str(exc)[:80]}"
        try:
            await session.rollback()
            await session.refresh(document)
            await _save_graph_status(session, document, "failed", msg)
        except Exception as refresh_exc:  # noqa: BLE001
            logger.debug("回滚后刷新文档失败 document=%s: %s", document.id, refresh_exc)
        return {
            "status": "failed",
            "nodes": 0,
            "relations": 0,
            "message": msg,
        }


async def run_document_graph_task(document_id: str) -> None:
    """后台异步抽图任务：独立会话运行，完成后写回 graph_status。"""
    from app.db import session_scope

    try:
        async with session_scope() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            await extract_document_graph(session, document)
    except Exception as exc:  # noqa: BLE001
        logger.warning("后台图谱抽取异常 document=%s: %s", document_id, exc)