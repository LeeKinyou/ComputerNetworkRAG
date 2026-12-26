"""辅导 Agent：LangGraph 状态图 + 工具调用 + 人工审批中断。

设计取舍：
- 用 StateGraph 承载固定阶段（分析 → 检索 → 计算 → 审批 → 组织 → 落库），
  每个阶段都可单独观测，演示时轨迹稳定；
- 审批用 `interrupt()`，恢复用 `Command(resume=...)`，thread_id 即 run_id；
- 未配置 LLM Key 时用确定性模板组织答案，配置后由模型润色，链路不变。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import weakref
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select, update

from app.auth import accounts as auth_accounts
from app.config import settings
from app.db import session_scope
from app.models import ChatSession, Message, Run, RunStep
from app.profile import build_profile, profile_prompt
from app.retrieval import retriever
from app.tools import subnet
from app.util import new_id

logger = logging.getLogger("cnrag.agent")

IP_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})(?:\s*/\s*(\d{1,2}))?")
# 仅匹配独立前缀（如“换成 /28 呢”），前面不能紧贴字母/数字/点，避免把 HTTP/2、HTTP/3 误判为 /2 子网
PREFIX_ONLY_RE = re.compile(r"(?:^|[^A-Za-z0-9.])/\s*(\d{1,2})(?!\d)")
SUBNET_CONTEXT_RE = re.compile(r"(子网|掩码|网段|主机数|广播|网络地址|可用主机|cidr|前缀|划分子网)", re.IGNORECASE)
WRITE_INTENT_RE = re.compile(r"(重建.{0,8}索引|重新索引|导入文档|发布索引|批量导入|删除文档|覆盖索引)")
CONCEPT_QUERY_RE = re.compile(r"(什么意思|是什么|原理|区别|为什么|如何理解|解释一下|概念|作用)")
IMPERATIVE_WRITE_RE = re.compile(r"(帮我|请|执行|立即|马上|开始|把.{0,12}入库)")

TERMINAL = {"completed", "failed", "cancelled", "partial"}


class TutorState(TypedDict, total=False):
    run_id: str
    session_id: str
    course_id: str
    question: str
    mode: str
    allow_approval: bool
    write_denied: bool
    profile: dict
    needs_approval: bool
    plan: list[dict]
    evidence: list[dict]
    cards: list[dict]
    answer: str
    status: str
    approval: str
    # 同一会话里上一轮已完成运行的引用：追问时作为兜底上下文
    previous: dict


async def emit(run_id: str, event_type: str, payload: dict) -> int:
    """写入一条持久事件并推进 run.latest_seq，SSE 连接靠轮询补齐。"""
    async with session_scope() as session:
        run = await session.get(Run, run_id)
        if run is None:
            return 0
        seq = (run.latest_seq or 0) + 1
        run.latest_seq = seq
        session.add(
            RunStep(
                id=new_id(),
                run_id=run_id,
                seq=seq,
                type=event_type,
                payload={**payload, "run_id": run_id, "seq": seq},
            )
        )
        return seq


async def _set_status(run_id: str, status: str, **fields: Any) -> None:
    async with session_scope() as session:
        run = await session.get(Run, run_id)
        if run is None:
            return
        run.status = status
        for key, value in fields.items():
            setattr(run, key, value)


def _extract_ip_prefix(question: str, previous: dict | None = None) -> tuple[str, int] | None:
    """从当前问题提取 IPv4 与前缀；追问只改前缀（如“换成 /28 呢”）时沿用上一轮 IP。"""
    match = IP_RE.search(question)
    if match:
        ip_str = match.group(1)
        if match.group(2) is not None:
            prefix = int(match.group(2))
            if ip_str == "0.0.0.0" and prefix == 0 and not SUBNET_CONTEXT_RE.search(question):
                return None
            return ip_str, prefix
        # 裸 IP（如 127.0.0.1 / 8.8.8.8）只有在明确问子网/掩码/网段计算时才按 /24 补全
        if SUBNET_CONTEXT_RE.search(question):
            return ip_str, 24
        return None
    prefix_match = PREFIX_ONLY_RE.search(question)
    if not prefix_match or not previous:
        return None
    prefix = int(prefix_match.group(1))
    if not (8 <= prefix <= 32):
        return None
    prev_ip = str(previous.get("ip") or "")
    if not prev_ip:
        prev_match = IP_RE.search(str(previous.get("question") or ""))
        if prev_match:
            prev_ip = prev_match.group(1)
    if not prev_ip:
        return None
    return prev_ip, prefix


def _plan(
    question: str,
    needs_approval: bool,
    mode: str = "agent",
    previous: dict | None = None,
) -> list[dict]:
    steps = [
        {"key": "understand", "goal": "理解问题并确定需要的课程范围"},
        {"key": "retrieve", "goal": "检索课程文档中的相关片段"},
    ]
    if mode != "rag":
        if _extract_ip_prefix(question, previous):
            steps.append({"key": "calculate", "goal": "按前缀计算网络地址、广播地址与可用主机数"})
        if needs_approval:
            steps.append({"key": "approval", "goal": "写操作需要人工确认后执行"})
    steps.append({"key": "compose", "goal": "组织回答并标注引用来源"})
    return steps


async def analyze_node(state: TutorState) -> dict:
    question = state["question"]
    mode = "rag" if str(state.get("mode") or "") == "rag" else "agent"
    raw_write = bool(WRITE_INTENT_RE.search(question)) and not (
        CONCEPT_QUERY_RE.search(question) and not IMPERATIVE_WRITE_RE.search(question)
    )
    allow_approval = bool(state.get("allow_approval", True))
    needs_approval = raw_write and allow_approval
    write_denied = raw_write and not allow_approval
    plan = _plan(question, needs_approval, mode, state.get("previous"))
    profile = state.get("profile") or {}
    profile_note = (
        f"，已结合 {profile['covered']} 个知识点的练习记录" if profile.get("attempts") else ""
    )
    await emit(
        state["run_id"],
        "step_start",
        {
            "step": "analyze",
            "title": "理解问题",
            "detail": (
                f"检索增强模式：{len(plan)} 个步骤"
                if mode == "rag"
                else f"智能体模式：识别到 {len(plan)} 个步骤"
                + ("，包含写操作" if needs_approval else "")
            )
            + profile_note,
        },
    )
    await emit(
        state["run_id"],
        "plan",
        {"items": [{"id": item["key"], "goal": item["goal"], "status": "pending"} for item in plan]},
    )
    return {"needs_approval": needs_approval, "write_denied": write_denied, "plan": plan}


async def retrieve_node(state: TutorState) -> dict:
    started = time.perf_counter()
    await emit(
        state["run_id"],
        "action",
        {"tool": "search_course", "input": {"query": state["question"], "top_k": 4}},
    )
    if not retriever.ready:
        async with session_scope() as session:
            await retriever.refresh(session)
    profile = state.get("profile") or {}
    boost_chapters = set(profile.get("weak_chapters") or [])
    evidence = await asyncio.to_thread(
        retriever.search,
        state["question"],
        top_k=4,
        boost_chapters=boost_chapters or None,
    )

    # 追问兜底：仅当本轮新鲜命中不足 2 条（通常是省略主语的短追问）时，沿用上一轮引用最多 2 条，
    # 避免用户在同会话切换新话题时被上一轮无关切片污染。
    previous = state.get("previous") or {}
    carried = 0
    if len(evidence) < 2 and previous.get("citations"):
        seen = {(item.get("document_id"), item.get("chunk_id")) for item in evidence}
        for item in previous["citations"]:
            key = (item.get("document_id"), item.get("chunk_id"))
            if key in seen or not item.get("chunk_id"):
                continue
            seen.add(key)
            evidence.append({**item, "carried_over": True})
            carried += 1
            if carried >= 2:
                break

    elapsed = int((time.perf_counter() - started) * 1000)
    summary = f"命中 {len(evidence)} 个课程片段"
    if carried:
        summary += f"（沿用上一轮引用 {carried} 条）"
    await emit(
        state["run_id"],
        "observation",
        {
            "tool": "search_course",
            "status": "ok" if evidence else "empty",
            "elapsed_ms": elapsed,
            "count": len(evidence),
            "profile_boost": sorted(boost_chapters),
            "carried_over": carried,
            "summary": summary if evidence else "没有命中课程片段",
        },
    )
    return {"evidence": evidence}


async def calculate_node(state: TutorState) -> dict:
    extracted = _extract_ip_prefix(state["question"], state.get("previous"))
    if not extracted:
        return {"cards": []}
    ip, prefix = extracted
    policy = "point_to_point" if prefix == 31 else ("host_route" if prefix == 32 else "traditional_lan")
    await emit(
        state["run_id"],
        "action",
        {"tool": "subnet", "input": {"ip": ip, "prefix": prefix, "address_policy": policy}},
    )
    result = subnet(ip, prefix, policy)
    elapsed = result.elapsed_ms
    if result.status != "ok":
        await emit(
            state["run_id"],
            "observation",
            {"tool": "subnet", "status": result.status, "elapsed_ms": elapsed, "error_code": result.error_code},
        )
        return {"cards": []}
    data = result.data
    await emit(
        state["run_id"],
        "observation",
        {
            "tool": "subnet",
            "status": "ok",
            "elapsed_ms": elapsed,
            "summary": f"网络 {data['network_address']}，可用 {data['usable_host_count']} 个主机",
        },
    )
    cards = [
        {
            "type": "calculation",
            "tool": "subnet",
            "title": f"/{prefix} 子网计算",
            "data": data,
        }
    ]
    return {"cards": cards}


async def approval_node(state: TutorState) -> dict:
    if not state.get("needs_approval"):
        return {}
    run_id = state["run_id"]
    input_id = f"apv_{hashlib.sha1(run_id.encode()).hexdigest()[:10]}"
    prompt = "该请求会修改课程索引，需要你确认后执行。"
    async with session_scope() as session:
        run = await session.get(Run, run_id)
        first_time = run is not None and run.pending_input is None
    if first_time:
        pending = {
            "input_id": input_id,
            "kind": "approval",
            "prompt": prompt,
            "tool_call_id": "reindex_course",
            "args_hash": hashlib.sha1(json.dumps({"course_id": state["course_id"]}, sort_keys=True).encode()).hexdigest()[:16],
        }
        await _set_status(run_id, "waiting_user", pending_input=pending)
        await emit(run_id, "input.required", {"pending_input": pending})

    decision = interrupt(
        {
            "input_id": input_id,
            "kind": "approval",
            "prompt": prompt,
            "approve_label": "批准并继续",
            "reject_label": "取消操作",
        }
    )
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else False
    await emit(
        run_id,
        "resumed",
        {"input_id": input_id, "approved": approved},
    )
    if not approved:
        return {"status": "cancelled", "answer": "已按你的选择取消这次索引修改，课程内容保持不变。"}
    return {"approval": "approved"}


async def compose_node(state: TutorState) -> dict:
    if state.get("status") == "cancelled":
        return {}
    question = state["question"]
    evidence = state.get("evidence", [])
    cards = state.get("cards", [])

    parts: list[str] = []
    if cards:
        data = cards[0]["data"]
        parts.append(
            f"**{question.strip()}**\n\n"
            f"- 网络地址：`{data['network_address']}`\n"
            f"- 广播地址：`{data['broadcast_address']}`\n"
            f"- 可用主机范围：`{data['first_host']}` – `{data['last_host']}`\n"
            f"- 可用主机数：**{data['usable_host_count']}**（块大小 {data['block_size']}）\n"
            f"- 掩码：`{data['mask']}`，地址约定：{data['address_policy']}"
        )
        if data["warnings"]:
            parts.append("注意：" + "；".join(data["warnings"]))
    if evidence:
        excerpts = "\n".join(
            f"> {item['excerpt'].strip()[:180]}\n>\n> — {item['title']} · {' / '.join(item['locator']['section_path']) or '正文'}"
            for item in evidence[:2]
        )
        parts.append(f"课程原文：\n\n{excerpts}")
    if not parts:
        parts.append(
            "这个问题暂时没有命中课程原文。可以换个说法，或先把相关章节文档加入知识库；"
            "我也可以按计算机网络的一般定义回答，但不会标注课程引用。"
        )
    answer = "\n\n".join(parts)
    approval = state.get("approval")
    if approval == "approved":
        async with session_scope() as session:
            await retriever.refresh(session)
        chunk_count = len(getattr(retriever, "_records", []))
        suffix = f"，已重新加载课程检索索引（共 {chunk_count} 个切片）" if chunk_count else "，已重新加载课程检索索引"
        answer = f"已按你的确认执行索引重建{suffix}。\n\n" + answer
    elif state.get("write_denied"):
        answer = (
            "课程索引重建、文档导入或删除属于教师管理操作，当前学生账号无权执行；如需更新课件请联系任课教师。\n\n"
            + answer
        )
    if settings.llm_ready and approval != "approved":
        answer = await _polish_with_model(
            question, evidence, answer, state.get("profile") or {}, state.get("previous") or {}
        )
    return {"answer": answer}


async def _polish_with_model(
    question: str,
    evidence: list[dict],
    fallback: str,
    profile: dict | None = None,
    previous: dict | None = None,
) -> str:
    """有 Key 时用模型改写；失败不阻塞主流程。"""
    try:
        from langchain_openai import ChatOpenAI

        model = ChatOpenAI(
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            temperature=0.2,
            timeout=30,
        )
        context = "\n".join(item["excerpt"] for item in evidence[:3])
        profile_text = profile_prompt(profile)
        instruction = "你是计算机网络课程助教。基于给定课程片段回答问题，保持中文、简洁、不要编造引用。"
        if profile_text:
            instruction = f"{instruction}\n\n{profile_text}"
        prev_block = ""
        if previous and previous.get("question"):
            prev_answer = str(previous.get("answer") or "")[:240]
            prev_block = f"同会话上一轮提问：{previous['question']}\n上一轮回答摘要：{prev_answer}\n\n"
        prompt = (
            f"{instruction}\n"
            f"{prev_block}"
            f"问题：{question}\n课程片段：\n{context}\n\n已有草稿（可改写）：\n{fallback}"
        )
        response = await model.ainvoke(prompt)
        text = response.content if isinstance(response.content, str) else fallback
        return text.strip() or fallback
    except Exception as exc:  # noqa: BLE001
        logger.warning("模型润色失败，已回退模板回答：%s: %s", type(exc).__name__, exc)
        return fallback


async def finalize_node(state: TutorState) -> dict:
    run_id = state["run_id"]
    status = state.get("status", "completed")
    answer = state.get("answer", "")
    cards = state.get("cards", [])
    citations = state.get("evidence", [])
    if status != "cancelled":
        # 每 64 字符写一次流式片段，显著减少 SQLite 写锁竞争同时保持平滑流式体验
        for index in range(0, len(answer), 64):
            await emit(run_id, "token", {"text": answer[index : index + 64]})
            await asyncio.sleep(0.02)
    cancelled_by_user = False
    async with session_scope() as session:
        run = await session.get(Run, run_id)
        if run is None:
            return {}
        session_id = run.session_id
        # 条件更新：只有此刻仍未取消才写完成态，避免 cancel 与 finalize 并发时被覆盖
        updated = await session.execute(
            update(Run)
            .where(Run.id == run_id, Run.status != "cancelled")
            .values(
                answer_markdown=answer,
                cards=cards,
                citations=citations,
                status=status,
                pending_input=None,
            )
        )
        if not updated.rowcount:
            cancelled_by_user = True
        else:
            session.add(
                Message(
                    id=new_id(),
                    session_id=session_id,
                    role="assistant",
                    content=answer,
                )
            )
    if cancelled_by_user:
        await emit(
            run_id,
            "final",
            {"status": "cancelled", "answer_markdown": "", "cards": [], "citations": []},
        )
        return {}
    await emit(
        run_id,
        "final",
        {"status": status, "answer_markdown": answer, "cards": cards, "citations": citations},
    )
    return {}


def build_graph(checkpointer: Any | None = None):
    builder = StateGraph(TutorState)
    builder.add_node("analyze", analyze_node)
    builder.add_node("retrieve", retrieve_node)
    builder.add_node("calculate", calculate_node)
    builder.add_node("approval", approval_node)
    builder.add_node("compose", compose_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "analyze")
    builder.add_edge("analyze", "retrieve")
    builder.add_conditional_edges(
        "retrieve",
        lambda state: "compose" if str(state.get("mode") or "") == "rag" else "calculate",
        {"calculate": "calculate", "compose": "compose"},
    )
    builder.add_edge("calculate", "approval")
    builder.add_edge("approval", "compose")
    builder.add_edge("compose", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer or InMemorySaver())


agent_graph = build_graph()


def bind_checkpointer(checkpointer: Any) -> None:
    """由应用 lifespan 注入持久化检查点，替代进程内存储。"""
    global agent_graph
    agent_graph = build_graph(checkpointer)


_LOOP_SEMAPHORES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _concurrency_guard() -> asyncio.Semaphore:
    """按当前事件循环懒初始化并发信号量，接线 WORKER_CONCURRENCY 并兼容多 loop 测试。"""
    loop = asyncio.get_running_loop()
    sem = _LOOP_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(max(1, settings.worker_concurrency))
        _LOOP_SEMAPHORES[loop] = sem
    return sem


async def execute_run(run_id: str, resume: dict | None = None) -> None:
    """执行或恢复一次 run。受 WORKER_CONCURRENCY 并发限流，所有异常收敛为 run.failed。"""
    async with _concurrency_guard():
        await _execute_run_inner(run_id, resume=resume)


async def _execute_run_inner(run_id: str, resume: dict | None = None) -> None:
    try:
        async with session_scope() as session:
            run = await session.get(Run, run_id)
            if run is None:
                return
            if run.status in TERMINAL:
                return
            run.status = "running"

        config = {"configurable": {"thread_id": run_id}}
        if resume is not None:
            await agent_graph.ainvoke(Command(resume=resume), config=config)
        else:
            async with session_scope() as session:
                run = await session.get(Run, run_id)
                if run is None:
                    return
                allow_approval = True
                if settings.auth_enabled:
                    entry = auth_accounts().get(run.user_key or "")
                    allow_approval = bool(entry and entry[0] == "teacher")
                payload: dict[str, Any] = {
                    "run_id": run.id,
                    "session_id": run.session_id,
                    "course_id": run.course_id,
                    "question": run.question,
                    "mode": run.mode,
                    "allow_approval": allow_approval,
                }
                payload["profile"] = await build_profile(
                    session, run.user_key or "demo_user", run.course_id
                )
                # 追问上下文：同会话上一轮已完成的运行（引用 + 问题）
                previous = (
                    await session.execute(
                        select(Run)
                        .where(
                            Run.session_id == run.session_id,
                            Run.course_id == run.course_id,
                            Run.id != run.id,
                            Run.status == "completed",
                        )
                        .order_by(Run.created_at.desc())
                        .limit(1)
                    )
                ).scalars().first()
                prev_ip = ""
                if previous:
                    for card in previous.get("cards") if isinstance(previous, dict) else (previous.cards or []):
                        if isinstance(card, dict) and card.get("type") == "calculation":
                            prev_ip = str((card.get("data") or {}).get("ip") or "")
                            if prev_ip:
                                break
                payload["previous"] = (
                    {
                        "run_id": previous.id,
                        "question": previous.question,
                        "answer": (previous.answer_markdown or "")[:300],
                        "ip": prev_ip,
                        "citations": (previous.citations or [])[:3],
                    }
                    if previous
                    else {}
                )
            await agent_graph.ainvoke(payload, config=config)
    except Exception as exc:  # noqa: BLE001 - 对外只暴露安全错误码
        await emit(run_id, "run.failed", {"error_code": "AGENT_FAILED", "message": "运行失败，请重试"})
        await _set_status(
            run_id,
            "failed",
            error_code="AGENT_FAILED",
            error_message=str(exc)[:200],
            pending_input=None,
        )


async def start_run(run_id: str) -> None:
    asyncio.create_task(execute_run(run_id))
