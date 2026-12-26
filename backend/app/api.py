"""HTTP 接口：课程、图谱、文档、检索、会话与运行事件。前缀 /api/v2。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import TERMINAL, emit, execute_run, start_run
from app.auth import (
    accounts as auth_accounts,
    analytics_scope,
    authenticate,
    clear_session_cookie,
    current_account,
    ensure_owner,
    require_teacher,
    scoped_user_key,
    set_session_cookie,
)
from app.config import settings
from app.db import get_session
from app.doc_graph import (
    DEFAULT_GROUP,
    DEFAULT_NODE_KIND,
    clear_document_graph,
    concept_key,
    extract_document_graph,
    normalize_node_kind,
    run_document_graph_task,
)
from app.ingest import IngestError, ingest_document
from app.assignment_import import AssignmentImportError, parse_assignment_text
from app.grader import grade_item, pending_result, rule_grade
from app.models import (
    Assignment,
    AssignmentItem,
    Attempt,
    Chapter,
    ChatSession,
    Chunk,
    Concept,
    ConceptEdge,
    Course,
    Document,
    DocumentConcept,
    DocumentConceptEdge,
    Message,
    Question,
    Run,
    RunStep,
    StudyNote,
    Submission,
    SubmissionItem,
    SubnetDrillAttempt,
    User,
    UserPlanPreference,
)
from app.practice import answer_summary
from app.profile import build_profile
from app.retrieval import retriever
from app.seed import COURSE_ID
from app.tools import get_concept, subnet
from app.util import iso, local_date, local_today, new_id, utcnow

router = APIRouter(prefix="/api/v2")

MEDIA_ROOT = Path(__file__).resolve().parent / "media"
UPLOAD_ROOT = MEDIA_ROOT / "uploads"
UPLOAD_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
HEIC_TYPES = {"image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}
MAX_IMAGES_PER_ITEM = 3
SessionDep = Annotated[AsyncSession, Depends(get_session)]


class RunCreate(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    mode: str = "rag"
    user_key: str | None = Field(default=None, max_length=64)


class RunInput(BaseModel):
    input_id: str
    approved: bool


class SessionCreate(BaseModel):
    course_id: str = COURSE_ID
    title: str | None = None
    user_key: str | None = Field(default=None, max_length=64)


class SearchRequest(BaseModel):
    course_id: str = COURSE_ID
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _owner_of(row) -> str:
    """历史数据没有 user_key，按单用户时代的默认身份兜底。"""
    return getattr(row, "user_key", None) or "demo_user"


def _require_owner(row, user_key: str, message: str) -> None:
    """按 id 读/写的接口统一在这里校验归属：不匹配一律 404，不暴露对象是否存在。"""
    if row is None or _owner_of(row) != user_key:
        raise _fail(404, "NOT_FOUND", message)


def _is_teacher(request: Request) -> bool:
    """AUTH_ENABLED=false 的本地演示按教师权限处理，便于单机走通全流程。"""
    account = current_account(request)
    return account is None or account.role == "teacher"


def _require_teacher_request(request: Request, message: str = "仅教师可执行该操作") -> None:
    if not _is_teacher(request):
        raise _fail(403, "FORBIDDEN", message)


@router.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "db_backend": settings.db_backend,
        "auth_enabled": settings.auth_enabled,
        "llm_ready": settings.llm_ready,
        "vision_ready": settings.vision_ready,
        "retriever_ready": retriever.ready,
        "vector_mode": retriever.vector_mode,
        "embedder": retriever.embedder_label,
    }


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


async def _user_profile(session: AsyncSession, user_key: str) -> dict:
    """账号展示资料：库里没有记录时回退到 user_key，保证旧账号也能登录。"""
    row = await session.get(User, user_key)
    return {
        "display_name": row.display_name if row else user_key,
        "note": row.note if row else "",
    }


@router.post("/auth/login")
async def login(payload: LoginIn, response: Response, session: SessionDep) -> dict:
    account = authenticate(payload.username, payload.password)
    if account is None:
        raise _fail(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    set_session_cookie(response, account)
    profile = await _user_profile(session, account.user_key)
    return {"authenticated": True, "user": account.as_dict() | profile}


@router.get("/auth/me")
async def auth_me(request: Request, session: SessionDep) -> dict:
    account = current_account(request)
    profile = await _user_profile(session, account.user_key) if account else None
    demo_accounts: list[dict] = []
    if settings.is_beta:
        user_rows = {
            row.user_key: row
            for row in (await session.execute(select(User))).scalars().all()
        }
        for username, (role, password) in auth_accounts().items():
            row = user_rows.get(username)
            demo_accounts.append(
                {
                    "username": username,
                    "password": password,
                    "role": role,
                    "label": row.display_name if row else ("教师" if role == "teacher" else username),
                    "hint": "教师端" if role == "teacher" else "学生端",
                }
            )
    return {
        "authenticated": bool(account),
        "auth_enabled": settings.auth_enabled,
        "beta_mode": settings.is_beta,
        "demo_accounts": demo_accounts,
        "user": (account.as_dict() | profile) if account else None,
    }


@router.get("/users")
async def list_users(request: Request, session: SessionDep) -> dict:
    """账号名单：教师看全部，学生只看到自己。

    前端的学生切换器据此渲染，不再依赖写死的姓名表。
    """
    account = current_account(request)
    stmt = select(User).order_by(User.role, User.user_key)
    if account is not None and account.role != "teacher":
        stmt = stmt.where(User.user_key == account.user_key)
    rows = (await session.execute(stmt)).scalars().all()
    return {
        "items": [
            {"user_key": row.user_key, "display_name": row.display_name, "role": row.role, "note": row.note}
            for row in rows
        ]
    }


@router.post("/auth/logout")
async def logout(response: Response) -> dict:
    clear_session_cookie(response)
    return {"authenticated": False}


@router.get("/meta")
async def meta(session: SessionDep) -> dict:
    course = await session.get(Course, COURSE_ID)
    concept_count = await session.scalar(select(func.count(Concept.id)))
    document_count = await session.scalar(select(func.count(Document.id)))
    chunk_count = await session.scalar(select(func.count(Chunk.id)))
    return {
        "course": {"id": course.id, "title": course.title} if course else None,
        "counts": {
            "concepts": concept_count or 0,
            "documents": document_count or 0,
            "chunks": chunk_count or 0,
        },
        "llm_ready": settings.llm_ready,
        "llm_model": settings.llm_model,
        "demo_questions": [
            "计算 192.168.10.137/27 的网络地址和可用主机数",
            "同一局域网内 ARP 是怎么工作的？",
            "把上面的前缀换成 /28 再算一次",
            "为什么要用 CIDR 做路由聚合？",
        ],
    }


@router.get("/courses")
async def list_courses(session: SessionDep) -> dict:
    courses = (await session.execute(select(Course))).scalars().all()
    return {
        "items": [
            {"id": c.id, "title": c.title, "description": c.description, "status": c.status}
            for c in courses
        ],
        "next_cursor": None,
    }


@router.get("/courses/{course_id}/chapters")
async def list_chapters(course_id: str, session: SessionDep) -> dict:
    chapters = (
        await session.execute(
            select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.sort_order)
        )
    ).scalars().all()
    return {
        "items": [
            {"id": c.id, "parent_id": c.parent_id, "title": c.title, "sort_order": c.sort_order}
            for c in chapters
        ]
    }


@router.get("/courses/{course_id}/concepts")
async def list_concepts(course_id: str, session: SessionDep) -> dict:
    concepts = (
        await session.execute(
            select(Concept).where(Concept.course_id == course_id).order_by(Concept.sort_order)
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": c.id,
                "chapter_id": c.chapter_id,
                "code": c.code,
                "title": c.title,
                "description": c.description,
            }
            for c in concepts
        ],
        "next_cursor": None,
    }


@router.get("/courses/{course_id}/graph")
async def course_graph(course_id: str, session: SessionDep) -> dict:
    chapters = (
        await session.execute(
            select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.sort_order)
        )
    ).scalars().all()
    chapter_order = {chapter.id: index for index, chapter in enumerate(chapters)}
    concepts = (
        await session.execute(select(Concept).where(Concept.course_id == course_id))
    ).scalars().all()
    edges = (
        await session.execute(select(ConceptEdge).where(ConceptEdge.course_id == course_id))
    ).scalars().all()
    question_counts = dict(
        (
            await session.execute(
                select(Question.concept_id, func.count(Question.id))
                .where(Question.course_id == course_id, Question.concept_id.is_not(None))
                .group_by(Question.concept_id)
            )
        ).all()
    )
    nodes = [
        {
            "id": c.id,
            "name": c.title,
            "category": chapter_order.get(c.chapter_id or "", 0),
            "desc": c.description,
            "chapter_id": c.chapter_id,
            "node_kind": "concept",
            "question_count": int(question_counts.get(c.id, 0)),
        }
        for c in concepts
    ]
    links = [{"source": e.source_id, "target": e.target_id, "kind": e.kind} for e in edges]
    graph_chapters = [{"id": c.id, "title": c.title, "kind": "chapter"} for c in chapters]

    # 上传文档抽取出的知识点：按「文档 + 语义分组(group_name)」在章节列表末尾追加彩色虚拟分组
    doc_concepts = (
        await session.execute(
            select(DocumentConcept)
            .where(DocumentConcept.course_id == course_id)
            .order_by(DocumentConcept.document_id, DocumentConcept.sort_order)
        )
    ).scalars().all()
    if doc_concepts:
        doc_ids = list(dict.fromkeys(row.document_id for row in doc_concepts))
        docs = (
            await session.execute(
                select(Document).where(Document.id.in_(doc_ids)).order_by(Document.created_at)
            )
        ).scalars().all()
        by_doc: dict[str, list[DocumentConcept]] = {}
        for row in doc_concepts:
            by_doc.setdefault(row.document_id, []).append(row)
        doc_group_index: dict[tuple[str, str], int] = {}
        doc_topics: dict[str, str] = {}
        for document in docs:
            topic = document.graph_topic or document.title or "上传文档"
            doc_topics[document.id] = topic
            rows = by_doc.get(document.id, [])
            groups = list(dict.fromkeys((row.group_name or DEFAULT_GROUP) for row in rows))
            for group in groups:
                doc_group_index[(document.id, group)] = len(graph_chapters)
                graph_chapters.append(
                    {
                        "id": _doc_graph_chapter_id(document.id, group),
                        "title": group,
                        "kind": "document",
                        "group": group,
                        "document_id": document.id,
                        "document_topic": topic,
                    }
                )
            for row in rows:
                group = row.group_name or DEFAULT_GROUP
                nodes.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "category": doc_group_index.get((document.id, group), len(chapters)),
                        "desc": row.description,
                        "chapter_id": _doc_graph_chapter_id(document.id, group),
                        "source": "document",
                        "document_id": document.id,
                        "document_topic": topic,
                        "group": group,
                        "node_kind": normalize_node_kind(row.node_kind),
                        "question_count": 0,
                    }
                )
        doc_edges = (
            await session.execute(
                select(DocumentConceptEdge).where(DocumentConceptEdge.course_id == course_id)
            )
        ).scalars().all()
        links.extend(
            {"source": e.source_id, "target": e.target_id, "kind": e.kind} for e in doc_edges
        )

    return {"nodes": nodes, "links": links, "chapters": graph_chapters}


def _doc_graph_chapter_id(document_id: str, group: str = "") -> str:
    if not group:
        return f"docgraph:{document_id}"
    digest = hashlib.md5(group.encode("utf-8")).hexdigest()[:6]
    return f"docgraph:{document_id}:{digest}"


async def _document_concept_detail(session: SessionDep, concept: DocumentConcept) -> dict:
    """文档抽取知识点的详情：出处直接取所属文档里包含该名称的分块。"""
    document = await session.get(Document, concept.document_id)
    doc_concepts = (
        await session.execute(
            select(DocumentConcept).where(DocumentConcept.document_id == concept.document_id)
        )
    ).scalars().all()
    names = {row.id: row.name for row in doc_concepts}
    edges = (
        await session.execute(
            select(DocumentConceptEdge).where(
                (DocumentConceptEdge.source_id == concept.id)
                | (DocumentConceptEdge.target_id == concept.id)
            )
        )
    ).scalars().all()
    chunks = (
        await session.execute(
            select(Chunk)
            .where(Chunk.document_id == concept.document_id)
            .order_by(Chunk.ordinal)
        )
    ).scalars().all()
    needle = concept_key(concept.name)
    picked = [chunk for chunk in chunks if chunk.id == concept.chunk_id]
    if not picked and needle:
        picked = [
            chunk
            for chunk in chunks
            if needle
            in concept_key(" ".join(str(part) for part in (chunk.section_path or [])) + " " + chunk.text)
        ]
    if not picked:
        picked = chunks[:2]
    sources = [
        {
            "document_id": concept.document_id,
            "chunk_id": chunk.id,
            "title": (document.graph_topic or document.title) if document else "上传文档",
            "locator": {"section_path": chunk.section_path or [], "page": chunk.page},
            "excerpt": chunk.text[:200],
        }
        for chunk in picked[:2]
    ]
    question_count = await session.scalar(
        select(func.count(Question.id)).where(Question.concept_id == concept.id)
    )
    return {
        "id": concept.id,
        "title": concept.name,
        "description": concept.description,
        "chapter_id": _doc_graph_chapter_id(concept.document_id, concept.group_name or DEFAULT_GROUP),
        "group": concept.group_name or DEFAULT_GROUP,
        "document_id": concept.document_id,
        "document_topic": (document.graph_topic or document.title) if document else "上传文档",
        "node_kind": normalize_node_kind(concept.node_kind),
        "question_count": int(question_count or 0),
        "edges": [
            {"source": e.source_id, "target": e.target_id, "kind": e.kind}
            for e in edges
            if e.source_id in names and e.target_id in names
        ],
        "sources": sources,
    }


@router.get("/concepts/{concept_id}")
async def concept_detail(concept_id: str, session: SessionDep) -> dict:
    result = await get_concept(session, concept_id)
    if result.status != "ok":
        doc_concept = await session.get(DocumentConcept, concept_id)
        if doc_concept is None:
            raise _fail(404, "NOT_FOUND", "知识点不存在")
        return await _document_concept_detail(session, doc_concept)
    # 只在片段正文里真的出现概念名时才算出处，避免低分检索把无关章节塞给前端
    title = result.data["title"]
    hits = await asyncio.to_thread(retriever.search, title, top_k=4)
    related = [
        row
        for row in hits
        if title.lower() in f"{row.get('title', '')}{row.get('excerpt', '')}".lower()
    ][:2]
    question_count = await session.scalar(
        select(func.count(Question.id)).where(Question.concept_id == concept_id)
    )
    return {
        **result.data,
        "node_kind": DEFAULT_NODE_KIND,
        "question_count": int(question_count or 0),
        "sources": related,
    }


@router.get("/courses/{course_id}/documents")
async def list_documents(course_id: str, session: SessionDep) -> dict:
    documents = (
        await session.execute(
            select(Document).where(Document.course_id == course_id).order_by(Document.created_at.desc())
        )
    ).scalars().all()
    # 引用命中：按问答 citations 统计每份文档被多少个提问引用过（同一提问多片段只计一次），
    # 与文档详情的「被这些提问引用」保持同一口径。
    runs = (
        await session.execute(
            select(Run).where(Run.course_id == course_id, Run.status == "completed")
        )
    ).scalars().all()
    doc_hits: Counter[str] = Counter()
    for run in runs:
        doc_ids = {
            str(citation.get("document_id") or "") for citation in (run.citations or [])
        }
        for doc_id in doc_ids - {""}:
            doc_hits[doc_id] += 1
    graph_counts = dict(
        (
            await session.execute(
                select(DocumentConcept.document_id, func.count(DocumentConcept.id))
                .where(DocumentConcept.course_id == course_id)
                .group_by(DocumentConcept.document_id)
            )
        ).all()
    )
    return {
        "items": [
            {
                "id": d.id,
                "title": d.title,
                "filename": d.filename,
                "mime": d.mime,
                "size": d.size,
                "status": d.status,
                "chunk_count": d.chunk_count,
                "chapter_id": d.chapter_id,
                "citation_count": doc_hits.get(d.id, 0),
                "graph_node_count": int(graph_counts.get(d.id, 0)),
                "graph_topic": d.graph_topic or "",
                "graph_status": (
                    "ready"
                    if int(graph_counts.get(d.id, 0)) > 0 and (d.graph_status or "idle") == "idle"
                    else (d.graph_status or "idle")
                ),
                "graph_error": d.graph_error or "",
                "created_at": iso(d.created_at),
            }
            for d in documents
        ],
        "next_cursor": None,
    }


class DocumentPatch(BaseModel):
    chapter_id: str | None = Field(default=None, max_length=36)
    title: str | None = Field(default=None, min_length=1, max_length=200)


@router.post("/courses/{course_id}/documents", status_code=201)
async def upload_document(
    course_id: str,
    request: Request,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form()] = "",
    chapter_id: Annotated[str | None, Form()] = None,
    async_graph: Annotated[bool, Form()] = False,
) -> dict:
    _require_teacher_request(request, "仅教师可管理知识库")
    if course_id != COURSE_ID:
        raise _fail(404, "NOT_FOUND", "课程不存在")
    # 先按上限 +1 字节读，避免超大文件在校验前就整包进内存
    limit = settings.max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise _fail(413, "FILE_TOO_LARGE", f"文件超过 {limit} 字节上限")
    filename = file.filename or "upload.txt"
    clean_title = title.strip()
    effective_title = clean_title or Path(filename).stem
    existing_dup = (
        await session.execute(
            select(Document).where(
                Document.course_id == course_id,
                (Document.filename == filename) | (Document.title == effective_title),
            )
        )
    ).scalars().first()
    try:
        document = await ingest_document(
            session,
            course_id=course_id,
            chapter_id=chapter_id or None,
            title=clean_title,
            filename=filename,
            data=data,
            max_bytes=settings.max_upload_bytes,
        )
    except IngestError as exc:
        raise _fail(422, exc.code, exc.message) from exc
    await retriever.refresh(session)
    if async_graph:
        if settings.llm_ready:
            document.graph_status = "extracting"
            document.graph_error = ""
            await session.commit()
            asyncio.create_task(run_document_graph_task(document.id))
            graph = {
                "status": "extracting",
                "nodes": 0,
                "relations": 0,
                "message": "文档已入库并可检索，正在后台抽取知识图谱",
            }
        else:
            msg = "未配置大模型，无法抽取知识图谱"
            document.graph_status = "unavailable"
            document.graph_error = msg
            await session.commit()
            graph = {"status": "unavailable", "nodes": 0, "relations": 0, "message": msg}
    else:
        # 同步模式：上传后立即抽取并入图谱；抽取失败不影响文档本身入库与检索
        graph = await extract_document_graph(session, document)
    return {
        "id": document.id,
        "title": document.title,
        "chapter_id": document.chapter_id,
        "status": document.status,
        "chunk_count": document.chunk_count,
        "graph": graph,
        "duplicate_warning": (
            f"知识库中已存在同名文档「{existing_dup.title}」，如无需保留旧版可手动删除。"
            if existing_dup
            else None
        ),
    }


@router.patch("/documents/{document_id}")
async def update_document(
    document_id: str,
    payload: DocumentPatch,
    request: Request,
    session: SessionDep,
) -> dict:
    """更新文档章节归属或标题，并同步刷新检索器章节映射。"""
    _require_teacher_request(request, "仅教师可管理知识库")
    document = await session.get(Document, document_id)
    if document is None:
        raise _fail(404, "NOT_FOUND", "文档不存在")
    if payload.chapter_id is not None:
        document.chapter_id = payload.chapter_id or None
    if payload.title is not None:
        document.title = payload.title.strip()
    await session.commit()
    await retriever.refresh(session)
    return {
        "id": document.id,
        "title": document.title,
        "chapter_id": document.chapter_id,
    }


@router.post("/documents/{document_id}/graph")
async def rebuild_document_graph(
    document_id: str,
    request: Request,
    session: SessionDep,
    async_graph: bool = Query(default=False),
) -> dict:
    """手动重抽/回填某份文档的知识图谱（幂等，整份替换旧结果；支持后台异步避免 504）。"""
    _require_teacher_request(request, "仅教师可管理知识库")
    document = await session.get(Document, document_id)
    if document is None:
        raise _fail(404, "NOT_FOUND", "文档不存在")
    if async_graph:
        if not settings.llm_ready:
            msg = "未配置大模型，无法抽取知识图谱"
            document.graph_status = "unavailable"
            document.graph_error = msg
            await session.commit()
            return {"status": "unavailable", "nodes": 0, "relations": 0, "message": msg}
        document.graph_status = "extracting"
        document.graph_error = ""
        await session.commit()
        asyncio.create_task(run_document_graph_task(document.id))
        return {
            "status": "extracting",
            "nodes": 0,
            "relations": 0,
            "message": "已开始后台重新抽取知识图谱",
        }
    return await extract_document_graph(session, document)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: str, request: Request, session: SessionDep) -> Response:
    _require_teacher_request(request, "仅教师可管理知识库")
    document = await session.get(Document, document_id)
    if document is None:
        raise _fail(404, "NOT_FOUND", "文档不存在")
    if document.id.startswith("doc_seed"):
        raise _fail(403, "FORBIDDEN", "预置文档不可删除")
    # 显式清理分块与文档抽取出的图谱：历史 SQLite 库可能未开启外键，不能只依赖级联
    await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    await clear_document_graph(session, document_id)
    await session.delete(document)
    await session.commit()
    await retriever.refresh(session)
    return Response(status_code=204)


@router.get("/documents/{document_id}/chunks")
async def document_chunks(
    document_id: str,
    session: SessionDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    around_chunk_id: str | None = Query(default=None),
) -> dict:
    document = await session.get(Document, document_id)
    if document is None:
        raise _fail(404, "NOT_FOUND", "文档不存在")
    total = int(
        await session.scalar(select(func.count(Chunk.id)).where(Chunk.document_id == document_id)) or 0
    )
    resolved_offset = offset
    if around_chunk_id:
        target_ordinal = await session.scalar(
            select(Chunk.ordinal).where(Chunk.id == around_chunk_id, Chunk.document_id == document_id)
        )
        if target_ordinal is not None:
            resolved_offset = max(0, int(target_ordinal) - limit // 3)
            if resolved_offset + limit > total:
                resolved_offset = max(0, total - limit)
    chunks = (
        await session.execute(
            select(Chunk)
            .where(Chunk.document_id == document_id)
            .order_by(Chunk.ordinal)
            .offset(resolved_offset)
            .limit(limit)
        )
    ).scalars().all()
    return {
        "total": total,
        "offset": resolved_offset,
        "limit": limit,
        "items": [
            {
                "chunk_id": c.id,
                "ordinal": c.ordinal,
                "section_path": c.section_path,
                "page": c.page,
                "text": c.text,
            }
            for c in chunks
        ],
    }


@router.get("/documents/{document_id}/citations")
async def document_citations(
    document_id: str,
    request: Request,
    session: SessionDep,
    limit: int = Query(default=4, ge=1, le=20),
) -> dict:
    """这份材料被哪些提问引用过：按分块统计命中次数，并列出最近被引用的提问（学生仅看本人提问）。"""
    document = await session.get(Document, document_id)
    if document is None:
        raise _fail(404, "NOT_FOUND", "文档不存在")

    stmt = (
        select(Run)
        .where(Run.course_id == document.course_id, Run.status == "completed")
        .order_by(Run.created_at.desc())
    )
    account = current_account(request)
    if account is not None and account.role != "teacher":
        stmt = stmt.where(Run.user_key == account.user_key)
    runs = (await session.execute(stmt)).scalars().all()

    chunk_hits: Counter[str] = Counter()
    run_total = 0
    seen_questions: set[str] = set()
    items: list[dict] = []
    for run in runs:
        hits = [
            citation
            for citation in (run.citations or [])
            if str(citation.get("document_id") or "") == document_id
        ]
        if not hits:
            continue
        run_total += 1
        for citation in hits:
            chunk_id = str(citation.get("chunk_id") or "")
            if chunk_id:
                chunk_hits[chunk_id] += 1
        if len(items) < limit:
            question = (run.question or "").strip()
            if question in seen_questions:
                continue
            seen_questions.add(question)
            best = max(hits, key=lambda citation: float(citation.get("score") or 0))
            items.append(
                {
                    "run_id": run.id,
                    "session_id": run.session_id,
                    "question": run.question,
                    "created_at": iso(run.created_at),
                    "chunk_id": best.get("chunk_id"),
                    "locator": best.get("locator"),
                    "excerpt": best.get("excerpt"),
                    "score": best.get("score"),
                    "hit_chunks": len({str(citation.get("chunk_id") or "") for citation in hits}),
                }
            )

    return {
        "document_id": document.id,
        "title": document.title,
        "run_total": run_total,
        "chunk_total": len(chunk_hits),
        "chunk_counts": dict(chunk_hits),
        "items": items,
    }


@router.post("/search")
async def search(payload: SearchRequest, session: SessionDep) -> dict:
    # 当前只加载一门课程：显式校验，避免接收后忽略导致多课程时跨课召回
    if payload.course_id != COURSE_ID:
        raise _fail(404, "NOT_FOUND", "课程不存在")
    if not retriever.ready:
        await retriever.refresh(session)
    results = await asyncio.to_thread(retriever.search, payload.query, top_k=payload.top_k)
    return {"items": results, "total": len(results)}


@router.get("/sources/{chunk_id}")
async def source_detail(chunk_id: str) -> dict:
    detail = retriever.read_source(chunk_id, neighbor_count=1)
    if detail is None:
        raise _fail(404, "NOT_FOUND", "片段不存在或索引未就绪")
    return detail


@router.post("/chat-sessions", status_code=201)
async def create_session(payload: SessionCreate, request: Request, session: SessionDep) -> dict:
    user_key = ensure_owner(current_account(request), payload.user_key)
    chat = ChatSession(
        id=new_id(),
        course_id=payload.course_id,
        title=payload.title or "新会话",
        user_key=user_key,
    )
    session.add(chat)
    await session.commit()
    return {"id": chat.id, "course_id": chat.course_id, "title": chat.title}


@router.get("/chat-sessions")
async def list_sessions(
    session: SessionDep,
    course_id: str | None = None,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    query = select(ChatSession).order_by(ChatSession.created_at.desc())
    if course_id:
        query = query.where(ChatSession.course_id == course_id)
    query = query.where(ChatSession.user_key == user_key)
    sessions = (await session.execute(query)).scalars().all()
    session_ids = [item.id for item in sessions]
    runs_by_session: dict[str, list[Run]] = {}
    if session_ids:
        all_runs = (
            await session.execute(
                select(Run)
                .where(Run.session_id.in_(session_ids))
                .order_by(Run.created_at.desc())
            )
        ).scalars().all()
        for run in all_runs:
            runs_by_session.setdefault(run.session_id, []).append(run)
    items = []
    for item in sessions:
        session_runs = runs_by_session.get(item.id, [])
        last_run = session_runs[0] if session_runs else None
        items.append(
            {
                "id": item.id,
                "course_id": item.course_id,
                "title": item.title,
                "created_at": iso(item.created_at),
                "run_count": len(session_runs),
                "last_run": {
                    "run_id": last_run.id,
                    "question": last_run.question,
                    "status": last_run.status,
                    "mode": last_run.mode,
                    "created_at": iso(last_run.created_at),
                }
                if last_run
                else None,
            }
        )
    return {"items": items}


class SessionPatch(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    user_key: str | None = Field(default=None, max_length=64)


@router.patch("/chat-sessions/{session_id}")
async def update_session(
    session_id: str,
    payload: SessionPatch,
    request: Request,
    session: SessionDep,
) -> dict:
    owner_key = ensure_owner(current_account(request), payload.user_key)
    chat = await session.get(ChatSession, session_id)
    _require_owner(chat, owner_key, "会话不存在")
    title = payload.title.strip()[:120]
    if not title:
        raise _fail(422, "INVALID_TITLE", "会话标题不能为空")
    chat.title = title
    await session.commit()
    return {"id": chat.id, "title": chat.title}


@router.delete("/chat-sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    request: Request,
    session: SessionDep,
    user_key: str | None = None,
) -> Response:
    owner_key = ensure_owner(current_account(request), user_key)
    chat = await session.get(ChatSession, session_id)
    _require_owner(chat, owner_key, "会话不存在")
    run_ids = list(
        (await session.execute(select(Run.id).where(Run.session_id == session_id))).scalars().all()
    )
    if run_ids:
        await session.execute(delete(RunStep).where(RunStep.run_id.in_(run_ids)))
        await session.execute(delete(Run).where(Run.id.in_(run_ids)))
    await session.execute(delete(Message).where(Message.session_id == session_id))
    await session.delete(chat)
    await session.commit()
    return Response(status_code=204)


@router.get("/chat-sessions/{session_id}/runs")
async def list_session_runs(
    session_id: str,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    """返回同一会话下的全部运行轮次与轨迹步骤，支持问答页多轮上下文回放。"""
    chat = await session.get(ChatSession, session_id)
    _require_owner(chat, user_key, "会话不存在")
    runs = (
        await session.execute(
            select(Run).where(Run.session_id == session_id).order_by(Run.created_at.asc())
        )
    ).scalars().all()
    run_ids = [run.id for run in runs]
    steps_by_run: dict[str, list[dict]] = {}
    if run_ids:
        steps = (
            await session.execute(
                select(RunStep)
                .where(RunStep.run_id.in_(run_ids))
                .order_by(RunStep.run_id, RunStep.seq.asc())
            )
        ).scalars().all()
        for step in steps:
            steps_by_run.setdefault(step.run_id, []).append(
                {"seq": step.seq, "type": step.type, "payload": step.payload}
            )
    return {
        "session_id": session_id,
        "title": chat.title,
        "items": [
            {
                "run_id": run.id,
                "session_id": run.session_id,
                "mode": run.mode,
                "status": run.status,
                "question": run.question,
                "answer_markdown": run.answer_markdown,
                "citations": run.citations or [],
                "cards": run.cards or [],
                "pending_input": run.pending_input,
                "error_code": run.error_code,
                "latest_seq": run.latest_seq,
                "created_at": iso(run.created_at),
                "steps": steps_by_run.get(run.id, []),
            }
            for run in runs
        ],
    }


class NoteCreate(BaseModel):
    course_id: str = COURSE_ID
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=20000)
    run_id: str | None = Field(default=None, max_length=36)
    user_key: str | None = Field(default=None, max_length=64)


@router.get("/notes")
async def list_notes(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    rows = (
        await session.execute(
            select(StudyNote)
            .where(StudyNote.course_id == course_id, StudyNote.user_key == user_key)
            .order_by(StudyNote.created_at.desc())
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "course_id": row.course_id,
                "run_id": row.run_id,
                "title": row.title,
                "content": row.content,
                "created_at": iso(row.created_at),
            }
            for row in rows
        ]
    }


@router.post("/notes", status_code=201)
async def create_note(payload: NoteCreate, request: Request, session: SessionDep) -> dict:
    user_key = ensure_owner(current_account(request), payload.user_key)
    if payload.run_id:
        existing = (
            await session.execute(
                select(StudyNote).where(
                    StudyNote.user_key == user_key,
                    StudyNote.run_id == payload.run_id,
                )
            )
        ).scalars().first()
        if existing is not None:
            existing.title = payload.title.strip()
            existing.content = payload.content.strip()
            await session.commit()
            return {
                "id": existing.id,
                "course_id": existing.course_id,
                "run_id": existing.run_id,
                "title": existing.title,
                "content": existing.content,
                "created_at": iso(existing.created_at),
            }
    note = StudyNote(
        id=new_id(),
        course_id=payload.course_id,
        user_key=user_key,
        run_id=payload.run_id,
        title=payload.title.strip(),
        content=payload.content.strip(),
    )
    session.add(note)
    await session.commit()
    return {
        "id": note.id,
        "course_id": note.course_id,
        "run_id": note.run_id,
        "title": note.title,
        "content": note.content,
        "created_at": iso(note.created_at),
    }


@router.delete("/notes/{note_id}", status_code=204)
async def delete_note(
    note_id: str,
    request: Request,
    session: SessionDep,
    user_key: str | None = None,
) -> Response:
    owner_key = ensure_owner(current_account(request), user_key)
    note = await session.get(StudyNote, note_id)
    _require_owner(note, owner_key, "笔记不存在")
    await session.delete(note)
    await session.commit()
    return Response(status_code=204)


@router.get("/chat-sessions/{session_id}/messages")
async def list_messages(
    session_id: str,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    chat = await session.get(ChatSession, session_id)
    _require_owner(chat, user_key, "会话不存在")
    messages = (
        await session.execute(
            select(Message).where(Message.session_id == session_id).order_by(Message.created_at)
        )
    ).scalars().all()
    return {
        "items": [
            {"id": m.id, "role": m.role, "content": m.content, "created_at": iso(m.created_at)}
            for m in messages
        ]
    }


@router.post("/chat-sessions/{session_id}/runs", status_code=202)
async def create_run(session_id: str, payload: RunCreate, request: Request, session: SessionDep) -> dict:
    user_key = ensure_owner(current_account(request), payload.user_key)
    chat = await session.get(ChatSession, session_id)
    if chat is None or _owner_of(chat) != user_key:
        raise _fail(404, "NOT_FOUND", "会话不存在")
    run = Run(
        id=new_id(),
        session_id=session_id,
        course_id=chat.course_id,
        mode=payload.mode,
        user_key=chat.user_key or user_key,
        question=payload.message,
        status="queued",
    )
    if chat.title in ("新会话", ""):
        chat.title = payload.message[:24]
    session.add(run)
    session.add(Message(id=new_id(), session_id=session_id, role="user", content=payload.message))
    await session.commit()

    await emit(run.id, "run.queued", {"status": "queued"})
    await start_run(run.id)
    return {
        "run_id": run.id,
        "session_id": session_id,
        "status": "queued",
        "events_url": f"/api/v2/runs/{run.id}/events",
    }


@router.get("/runs/pending")
async def pending_runs(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    """等待当前用户审批的运行，工作台可直接批准/拒绝，不必跳到问答页。

    注意：本路由必须定义在 `/runs/{run_id}` 之前，否则 "pending" 会被当成 run_id。
    """
    runs = (
        await session.execute(
            select(Run)
            .where(
                Run.course_id == course_id,
                Run.user_key == user_key,
                Run.status == "waiting_user",
            )
            .order_by(Run.created_at.desc())
        )
    ).scalars().all()
    session_rows = (
        await session.execute(select(ChatSession).where(ChatSession.course_id == course_id))
    ).scalars().all()
    titles = {row.id: row.title for row in session_rows}
    items = [
        {
            "run_id": run.id,
            "session_id": run.session_id,
            "session_title": titles.get(run.session_id, ""),
            "question": run.question,
            "pending_input": run.pending_input,
            "created_at": iso(run.created_at),
        }
        for run in runs
    ]
    return {"user_key": user_key, "total": len(items), "items": items}


@router.get("/runs/{run_id}")
async def get_run(
    run_id: str,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    run = await session.get(Run, run_id)
    _require_owner(run, user_key, "运行不存在")
    return {
        "run_id": run.id,
        "session_id": run.session_id,
        "status": run.status,
        "question": run.question,
        "answer_markdown": run.answer_markdown,
        "citations": run.citations or [],
        "cards": run.cards or [],
        "pending_input": run.pending_input,
        "error_code": run.error_code,
        "latest_seq": run.latest_seq,
        "created_at": iso(run.created_at),
    }


@router.get("/runs/{run_id}/steps")
async def run_steps(
    run_id: str,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    run = await session.get(Run, run_id)
    _require_owner(run, user_key, "运行不存在")
    steps = (
        await session.execute(
            select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
        )
    ).scalars().all()
    return {
        "items": [{"seq": step.seq, "type": step.type, "payload": step.payload} for step in steps]
    }


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: str,
    session: SessionDep,
    after_seq: int = 0,
    user_key: str = Depends(scoped_user_key),
) -> StreamingResponse:
    run = await session.get(Run, run_id)
    _require_owner(run, user_key, "运行不存在")

    async def stream():
        cursor = after_seq
        idle_ticks = 0
        terminal_ticks = 0
        while True:
            rows = []
            terminal = False
            async with AsyncSessionLocal() as session:
                run = await session.get(Run, run_id)
                if run is None or _owner_of(run) != user_key:
                    yield "event: error\ndata: {\"code\":\"NOT_FOUND\"}\n\n"
                    return
                rows = (
                    await session.execute(
                        select(RunStep)
                        .where(RunStep.run_id == run_id, RunStep.seq > cursor)
                        .order_by(RunStep.seq)
                        .limit(200)
                    )
                ).scalars().all()
                terminal = run.status in TERMINAL
            if rows:
                idle_ticks = 0
                terminal_ticks = 0
                for step in rows:
                    cursor = step.seq
                    yield (
                        f"id: {step.seq}\n"
                        f"event: {step.type}\n"
                        f"data: {json.dumps(step.payload, ensure_ascii=False)}\n\n"
                    )
                continue
            idle_ticks += 1
            if terminal:
                terminal_ticks += 1
                if terminal_ticks > 4:
                    return
            elif idle_ticks % 100 == 0:
                yield ": heartbeat\n\n"
            await asyncio.sleep(0.15)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/runs/{run_id}/inputs", status_code=202)
async def submit_input(
    run_id: str,
    payload: RunInput,
    request: Request,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    _require_teacher_request(request, "仅教师可审批课程写操作")
    run = await session.get(Run, run_id)
    _require_owner(run, user_key, "运行不存在")
    pending = run.pending_input or {}
    if run.status != "waiting_user" or pending.get("input_id") != payload.input_id:
        raise _fail(409, "RUN_NOT_WAITING", "当前运行不在等待审批状态")
    # 原子 CAS 更新，避免快速双击并发触发两次恢复；随后异步拉起 Agent 立即返回 202
    updated = await session.execute(
        update(Run).where(Run.id == run_id, Run.status == "waiting_user").values(status="running")
    )
    await session.commit()
    if not updated.rowcount:
        raise _fail(409, "RUN_NOT_WAITING", "该审批已被处理")
    asyncio.create_task(execute_run(run_id, resume={"approved": payload.approved}))
    await asyncio.sleep(0)
    return {"run_id": run_id, "status": "running"}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    run = await session.get(Run, run_id)
    _require_owner(run, user_key, "运行不存在")
    if run.status in TERMINAL:
        return {"run_id": run.id, "status": run.status, "cancel_requested": False}
    run.status = "cancelled"
    run.pending_input = None
    await session.commit()
    await emit(run_id, "run.cancelled", {"status": "cancelled"})
    return {"run_id": run.id, "status": "cancelled", "cancel_requested": True}


@router.get("/analytics/overview")
async def analytics_overview(
    request: Request,
    session: SessionDep,
    course_id: str = COURSE_ID,
    days: int | None = Query(default=None, ge=1, le=365),
) -> dict:
    """课程使用统计：教师看全班，学生只看自己的 run 记录。传 days 时按最近 N 天窗口聚合。"""
    account = current_account(request)
    stmt = select(Run).where(Run.course_id == course_id)
    if account is not None and account.role != "teacher":
        stmt = stmt.where(Run.user_key == account.user_key)
    all_runs = (await session.execute(stmt)).scalars().all()
    today = local_today(settings.app_timezone)
    week = [
        run
        for run in all_runs
        if run.created_at and (today - local_date(run.created_at, settings.app_timezone)).days < 7
    ]
    month = [
        run
        for run in all_runs
        if run.created_at and (today - local_date(run.created_at, settings.app_timezone)).days < 30
    ]
    runs = (
        [
            run
            for run in all_runs
            if run.created_at and (today - local_date(run.created_at, settings.app_timezone)).days < days
        ]
        if days is not None
        else all_runs
    )
    run_ids = [run.id for run in runs]
    tool_calls = 0
    if run_ids:
        tool_calls = int(
            await session.scalar(
                select(func.count())
                .select_from(RunStep)
                .where(RunStep.run_id.in_(run_ids), RunStep.type == "action")
            )
            or 0
        )

    daily = [
        {
            "date": (today - timedelta(days=offset)).isoformat(),
            "count": sum(
                1
                for run in all_runs
                if run.created_at
                and local_date(run.created_at, settings.app_timezone) == today - timedelta(days=offset)
            ),
        }
        for offset in range(13, -1, -1)
    ]

    question_counts = Counter(run.question.strip() for run in runs if run.question.strip())
    hot_questions = [
        {"question": text, "count": count} for text, count in question_counts.most_common(6)
    ]

    chapters = (
        await session.execute(
            select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.sort_order)
        )
    ).scalars().all()
    documents = (
        await session.execute(select(Document).where(Document.course_id == course_id))
    ).scalars().all()
    # 章节归因优先按 document_id 映射；标题只在旧引用缺 id 时兜底，避免同名文档串章节
    chapter_of_doc = {doc.id: doc.chapter_id for doc in documents}
    chapter_of_title = {doc.title: doc.chapter_id for doc in documents}
    chapter_hits: Counter[str] = Counter()
    doc_hits: Counter[str] = Counter()
    for run in runs:
        for citation in run.citations or []:
            title = str(citation.get("title") or "")
            doc_hits[title] += 1
            document_id = str(citation.get("document_id") or "")
            chapter_id = chapter_of_doc.get(document_id) or chapter_of_title.get(title)
            if chapter_id:
                chapter_hits[chapter_id] += 1
    total_hits = sum(chapter_hits.values()) or 1
    chapter_focus = [
        {"label": chapter.title, "value": round(chapter_hits[chapter.id] * 100 / total_hits)}
        for chapter in chapters
    ]

    return {
        "questions": len(runs),
        "questions_week": len(week),
        "questions_month": len(month),
        "pending_approvals": sum(1 for run in runs if run.status == "waiting_user"),
        "tool_calls": tool_calls,
        "completion_rate": (
            round(sum(1 for run in runs if run.status == "completed") * 100 / len(runs)) if runs else 0
        ),
        "mode_split": {
            "rag": sum(1 for run in runs if run.mode == "rag"),
            "agent": sum(1 for run in runs if run.mode != "rag"),
        },
        "daily": daily,
        "hot_questions": hot_questions,
        "chapter_focus": chapter_focus,
        "top_documents": [
            {"title": title, "count": count} for title, count in doc_hits.most_common(4)
        ],
        "documents": {
            "count": len(documents),
            "chunks": sum(doc.chunk_count for doc in documents),
        },
    }


class AttemptIn(BaseModel):
    question_id: str = Field(min_length=1, max_length=36)
    answer: str = Field(default="", max_length=8)
    user_key: str | None = Field(default=None, max_length=64)
    dry_run: bool = False


def _question_public(question: Question, chapter_title: str = "") -> dict:
    """题目对外结构：不下发答案与解析，提交后再返回。"""
    return {
        "id": question.id,
        "chapter_id": question.chapter_id,
        "chapter_title": chapter_title,
        "concept_id": question.concept_id,
        "type": question.type,
        "stem": question.stem,
        "options": question.options,
        "difficulty": question.difficulty,
        "image_url": question.image_url,
    }


@router.get("/questions")
async def list_questions(
    session: SessionDep,
    course_id: str = COURSE_ID,
    chapter_id: str | None = None,
    concept_id: str | None = None,
    concept_ids: str | None = None,
    question_ids: str | None = None,
    limit: int = Query(10, ge=1, le=100),
    shuffle: bool = True,
) -> dict:
    stmt = select(Question).where(Question.course_id == course_id)
    ordered_ids: list[str] | None = None
    if question_ids:
        # 错题重做：按指定题目组卷，排序以传入顺序为准，更符合复习预期
        ids = [item.strip() for item in question_ids.split(",") if item.strip()][:30]
        if ids:
            stmt = stmt.where(Question.id.in_(ids))
            ordered_ids = ids
            shuffle = False
    if chapter_id:
        stmt = stmt.where(Question.chapter_id == chapter_id)
    if concept_id:
        stmt = stmt.where(Question.concept_id == concept_id)
    if concept_ids:
        ids = [item.strip() for item in concept_ids.split(",") if item.strip()]
        if ids:
            stmt = stmt.where(Question.concept_id.in_(ids))
    questions = (await session.execute(stmt.order_by(Question.sort_order))).scalars().all()
    if ordered_ids is not None:
        rank = {question_id: index for index, question_id in enumerate(ordered_ids)}
        questions = sorted(questions, key=lambda question: rank.get(question.id, len(rank)))
    if shuffle and len(questions) > limit:
        questions = random.sample(questions, limit)
    else:
        questions = questions[:limit]
    chapters = (
        await session.execute(select(Chapter).where(Chapter.course_id == course_id))
    ).scalars().all()
    titles = {chapter.id: chapter.title for chapter in chapters}
    return {
        "course_id": course_id,
        "total": len(questions),
        "items": [_question_public(question, titles.get(question.chapter_id, "")) for question in questions],
    }


@router.get("/questions/{question_id}/reveal")
async def reveal_question(question_id: str, session: SessionDep) -> dict:
    """学生点「不确定，先看解析」时仅返回答案与解析，不记入猜测作答，避免污染掌握度画像。"""
    question = await session.get(Question, question_id)
    if question is None or question.course_id != COURSE_ID:
        raise _fail(404, "QUESTION_NOT_FOUND", "题目不存在")
    return {
        "question_id": question.id,
        "expected": question.answer,
        "explanation": question.explanation,
        "source": question.source,
    }


SUBNET_DRILL_POOL = [
    ("192.168.10.137", 27, "medium"),
    ("192.168.10.75", 26, "easy"),
    ("10.12.45.200", 26, "medium"),
    ("172.16.33.90", 28, "medium"),
    ("192.168.5.73", 29, "medium"),
    ("10.0.19.140", 25, "easy"),
    ("172.20.14.210", 27, "medium"),
    ("192.168.88.19", 30, "hard"),
    ("10.8.3.130", 23, "hard"),
    ("172.18.100.55", 28, "medium"),
    ("192.168.42.195", 26, "easy"),
    ("10.20.30.118", 29, "hard"),
    ("192.168.1.189", 27, "medium"),
    ("172.24.8.133", 25, "easy"),
    ("10.100.50.61", 28, "medium"),
    ("192.168.99.242", 29, "hard"),
    ("172.31.12.46", 27, "medium"),
    ("10.5.64.205", 26, "easy"),
    ("192.168.77.94", 28, "medium"),
    ("172.16.200.173", 30, "hard"),
    ("10.1.9.10", 23, "hard"),
    ("192.168.20.155", 25, "easy"),
    ("172.22.4.221", 27, "medium"),
    ("10.88.16.38", 29, "hard"),
]

ERROR_TYPE_LABELS = {
    "block_alignment": "块对齐错误（网络地址未按块大小取整）",
    "broadcast_calc": "广播地址错误（块边界或末主机混淆）",
    "usable_formula": "可用主机数忘减 2（未扣除网络与广播地址）",
    "other": "主机数或掩码换算偏差",
}


class SubnetDrillCheckIn(BaseModel):
    ip: str = Field(min_length=7, max_length=32)
    prefix: int = Field(ge=8, le=30)
    network_address: str = Field(default="", max_length=32)
    broadcast_address: str = Field(default="", max_length=32)
    usable_host_count: int | None = None
    user_key: str | None = Field(default=None, max_length=64)
    dry_run: bool = False


@router.get("/practice/subnet-drill")
async def list_subnet_drills(count: int = Query(5, ge=1, le=12)) -> dict:
    """生成一组 IPv4 子网划分填空题（不下发答案，交卷由确定性 subnet 工具批改）。"""
    picked = random.sample(SUBNET_DRILL_POOL, min(count, len(SUBNET_DRILL_POOL)))
    return {
        "items": [
            {
                "id": f"drill_{ip}_{prefix}",
                "ip": ip,
                "prefix": prefix,
                "cidr": f"{ip}/{prefix}",
                "difficulty": difficulty,
                "prompt": f"已知主机地址 {ip}/{prefix}（常规局域网约定），求所属子网的网络地址、广播地址与可用主机数。",
            }
            for ip, prefix, difficulty in picked
        ]
    }


@router.post("/practice/subnet-drill/check", status_code=201)
async def check_subnet_drill(
    payload: SubnetDrillCheckIn, request: Request, session: SessionDep
) -> dict:
    """用确定性 subnet 工具逐项判分并归因错因；dry_run=True 时仅演示不落库。"""
    account = current_account(request)
    user_key = (
        (account.user_key if account else (payload.user_key or "demo_user"))
        if payload.dry_run
        else ensure_owner(account, payload.user_key)
    )
    calc = subnet(payload.ip, payload.prefix, "traditional_lan")
    if calc.status != "ok":
        raise _fail(400, calc.error_code or "INVALID_SUBNET", "无效的 IPv4 地址或前缀")
    data = calc.data
    given_net = payload.network_address.strip().split("/")[0].strip()
    given_bcast = payload.broadcast_address.strip().split("/")[0].strip()
    given_usable = payload.usable_host_count

    net_ok = given_net == data["network_address"]
    bcast_ok = given_bcast == data["broadcast_address"]
    usable_ok = given_usable is not None and int(given_usable) == int(data["usable_host_count"])
    correct = net_ok and bcast_ok and usable_ok

    error_types: list[str] = []
    reasons: list[str] = []
    if not net_ok:
        error_types.append("block_alignment")
        reasons.append(
            f"网络地址应按块大小 {data['block_size']} 对齐，{payload.ip}/{payload.prefix} 落在 {data['network_address']}–{data['broadcast_address']} 区间。"
        )
    if not bcast_ok:
        error_types.append("broadcast_calc")
        if given_bcast == data["last_host"]:
            reasons.append(f"你填的是最后一个可用主机地址 {data['last_host']}，广播地址应是区间末尾 {data['broadcast_address']}。")
        else:
            reasons.append(f"广播地址为网络地址加上块大小减一：{data['broadcast_address']}。")
    if not usable_ok:
        error_types.append("usable_formula" if given_usable == data["block_size"] else "other")
        if given_usable == data["block_size"]:
            reasons.append(f"块大小为 {data['block_size']}，常规局域网需去掉网络与广播地址，可用主机为 {data['usable_host_count']}。")
        else:
            reasons.append(f"主机位为 {32 - payload.prefix} 位，可用主机数 = 2^{32 - payload.prefix} - 2 = {data['usable_host_count']}。")
    error_type = error_types[0] if error_types else ""

    if not payload.dry_run:
        session.add(
            SubnetDrillAttempt(
                course_id=COURSE_ID,
                user_key=user_key,
                ip=data["ip"],
                prefix=data["prefix"],
                is_correct=correct,
                error_type=error_type,
            )
        )
        await session.commit()

    return {
        "correct": correct,
        "fields": {"network": net_ok, "broadcast": bcast_ok, "usable": usable_ok},
        "expected": {
            "network_address": data["network_address"],
            "broadcast_address": data["broadcast_address"],
            "first_host": data["first_host"],
            "last_host": data["last_host"],
            "usable_host_count": data["usable_host_count"],
            "block_size": data["block_size"],
            "mask": data["mask"],
        },
        "error_type": error_type,
        "error_types": error_types,
        "error_label": ERROR_TYPE_LABELS.get(error_type, ""),
        "explanation": (
            f"全部正确！块大小 {data['block_size']}，可用范围 {data['first_host']} – {data['last_host']}。"
            if correct
            else " ".join(reasons)
        ),
    }


@router.get("/analytics/error-types")
async def analytics_error_types(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str | None = Depends(analytics_scope),
    days: int | None = Query(default=None, ge=1, le=365),
) -> dict:
    """子网计算真实错因分布：来自学生子网计算训练的确定性诊断记录。"""
    stmt = select(SubnetDrillAttempt).where(SubnetDrillAttempt.course_id == course_id)
    if user_key:
        stmt = stmt.where(SubnetDrillAttempt.user_key == user_key)
    if days is not None:
        stmt = stmt.where(SubnetDrillAttempt.created_at >= utcnow() - timedelta(days=days))
    rows = (await session.execute(stmt)).scalars().all()
    wrong = [row for row in rows if not row.is_correct and row.error_type]
    counts = Counter(row.error_type for row in wrong)
    total_wrong = len(wrong)
    items = [
        {
            "key": key,
            "label": label.split("（")[0],
            "detail": label,
            "count": counts.get(key, 0),
            "pct": round(counts.get(key, 0) * 100 / total_wrong) if total_wrong else 0,
        }
        for key, label in ERROR_TYPE_LABELS.items()
    ]
    items.sort(key=lambda item: (-item["count"], item["key"]))
    return {
        "total_drills": len(rows),
        "wrong_drills": total_wrong,
        "items": items,
    }


@router.get("/questions/recommended")
async def recommended_questions(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
    limit: int = Query(10, ge=1, le=30),
) -> dict:
    """按掌握度组卷：薄弱知识点优先巩固，其次未练概念，已掌握与暂缓概念垫底。"""
    questions = (
        await session.execute(select(Question).where(Question.course_id == course_id))
    ).scalars().all()
    attempts = (
        await session.execute(
            select(Attempt).where(Attempt.course_id == course_id, Attempt.user_key == user_key)
        )
    ).scalars().all()
    pref = await session.get(UserPlanPreference, user_key)
    skipped_set = set(pref.skipped_concepts or []) if pref else set()
    concepts = (await session.execute(select(Concept).where(Concept.course_id == course_id))).scalars().all()
    chapters = (await session.execute(select(Chapter).where(Chapter.course_id == course_id))).scalars().all()
    concept_titles = {concept.id: concept.title for concept in concepts}
    chapter_titles = {chapter.id: chapter.title for chapter in chapters}

    concept_stats: dict[str, dict[str, int]] = {}
    answered: set[str] = set()
    by_id = {question.id: question for question in questions}
    for attempt in attempts:
        answered.add(attempt.question_id)
        concept_id = by_id[attempt.question_id].concept_id if attempt.question_id in by_id else None
        if not concept_id:
            continue
        bucket = concept_stats.setdefault(concept_id, {"total": 0, "correct": 0})
        bucket["total"] += 1
        if attempt.is_correct:
            bucket["correct"] += 1

    def rank(question: Question) -> tuple[int, int, int, float]:
        is_skipped = 1 if question.concept_id and question.concept_id in skipped_set else 0
        stat = concept_stats.get(question.concept_id) if question.concept_id else None
        if not stat:
            priority = 1
        else:
            rate = stat["correct"] / stat["total"]
            priority = 0 if rate < 0.6 else 2 if rate < 0.8 else 3
        return (is_skipped, priority, 0 if question.id not in answered else 1, random.random())

    items: list[dict] = []
    for question in sorted(questions, key=rank)[:limit]:
        stat = concept_stats.get(question.concept_id) if question.concept_id else None
        title = concept_titles.get(question.concept_id or "", question.concept_id or "相关知识点")
        if not stat:
            reason = f"还没练过「{title}」" if question.concept_id else "换个章节的题试试"
        else:
            rate = round(stat["correct"] / stat["total"] * 100)
            if rate < 60:
                reason = f"「{title}」正确率 {rate}%，优先巩固"
            elif rate < 80:
                reason = f"「{title}」正确率 {rate}%，再练一轮"
            else:
                reason = f"「{title}」已掌握，换个角度检验"
        payload = _question_public(question, chapter_titles.get(question.chapter_id, ""))
        payload["reason"] = reason
        items.append(payload)
    return {"course_id": course_id, "total": len(items), "items": items}


@router.get("/analytics/concepts")
async def analytics_concepts(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str | None = Depends(analytics_scope),
    days: int | None = Query(default=None, ge=1, le=365),
) -> dict:
    """概念粒度学情：教师端看全班掌握分布，学生端可只看自己。传 days 时按最近 N 天窗口统计。"""
    concepts = (await session.execute(select(Concept).where(Concept.course_id == course_id))).scalars().all()
    questions = (
        await session.execute(select(Question).where(Question.course_id == course_id))
    ).scalars().all()
    stmt = select(Attempt).where(Attempt.course_id == course_id)
    if user_key:
        stmt = stmt.where(Attempt.user_key == user_key)
    if days is not None:
        cutoff = utcnow() - timedelta(days=days)
        stmt = stmt.where(Attempt.created_at >= cutoff)
    attempts = (await session.execute(stmt)).scalars().all()
    by_id = {question.id: question for question in questions}
    concept_id_set = {concept.id for concept in concepts}

    # 统一口径：同步并入已批主观作业与子网计算训练记录，保证图谱/导学/报告/计划掌握度一致
    sub_stmt = (
        select(SubmissionItem, AssignmentItem.concept_id, Submission.user_key, Submission.graded_at)
        .join(Submission, SubmissionItem.submission_id == Submission.id)
        .join(AssignmentItem, SubmissionItem.item_id == AssignmentItem.id)
        .where(
            Submission.course_id == course_id,
            Submission.status == "graded",
            SubmissionItem.source != "pending",
            AssignmentItem.concept_id.is_not(None),
        )
    )
    if user_key:
        sub_stmt = sub_stmt.where(Submission.user_key == user_key)
    if days is not None:
        sub_stmt = sub_stmt.where(Submission.graded_at >= utcnow() - timedelta(days=days))
    sub_evidence = (await session.execute(sub_stmt)).all()

    drill_evidence: list[SubnetDrillAttempt] = []
    subnet_targets = [cid for cid in ("cidr", "mask") if cid in concept_id_set]
    if subnet_targets:
        drill_stmt = select(SubnetDrillAttempt).where(SubnetDrillAttempt.course_id == course_id)
        if user_key:
            drill_stmt = drill_stmt.where(SubnetDrillAttempt.user_key == user_key)
        if days is not None:
            drill_stmt = drill_stmt.where(SubnetDrillAttempt.created_at >= utcnow() - timedelta(days=days))
        drill_evidence = list((await session.execute(drill_stmt)).scalars().all())

    buckets: dict[str, dict[str, object]] = {}
    per_student: dict[tuple[str, str], list[int]] = {}

    def record_evidence(owner: str, concept_id: str, ok: bool) -> None:
        bucket = buckets.setdefault(concept_id, {"total": 0, "correct": 0, "students": set()})
        bucket["total"] = int(bucket["total"]) + 1  # type: ignore[arg-type]
        if ok:
            bucket["correct"] = int(bucket["correct"]) + 1  # type: ignore[arg-type]
        students = bucket["students"]
        if isinstance(students, set):
            students.add(owner)
        pair = per_student.setdefault((owner, concept_id), [0, 0])
        pair[0] += 1
        if ok:
            pair[1] += 1

    for attempt in attempts:
        question = by_id.get(attempt.question_id)
        if not question or not question.concept_id:
            continue
        record_evidence(attempt.user_key, question.concept_id, bool(attempt.is_correct))
    for sub_item, concept_id, owner, _graded_at in sub_evidence:
        if concept_id and concept_id in concept_id_set:
            ok = bool(sub_item.max_score and (sub_item.score / sub_item.max_score) >= 0.6)
            record_evidence(owner, concept_id, ok)
    for drill in drill_evidence:
        for cid in subnet_targets:
            record_evidence(drill.user_key, cid, bool(drill.is_correct))

    items = []
    for concept in concepts:
        bucket = buckets.get(concept.id, {"total": 0, "correct": 0, "students": set()})
        total = int(bucket["total"])  # type: ignore[arg-type]
        correct = int(bucket["correct"])  # type: ignore[arg-type]
        students = bucket["students"]
        weak_students = sum(
            1
            for (owner, concept_id), (attempts_count, correct_count) in per_student.items()
            if concept_id == concept.id and attempts_count and correct_count / attempts_count < 0.6
        )
        rate = round(correct / total * 100) if total else 0
        if not total:
            state = "no_data"
        elif rate < 60:
            state = "weak"
        elif rate < 80:
            state = "normal"
        else:
            state = "mastered"
        items.append(
            {
                "concept_id": concept.id,
                "title": concept.title,
                "chapter_id": concept.chapter_id,
                "attempts": total,
                "correct": correct,
                "rate": rate,
                "students": len(students) if isinstance(students, set) else 0,
                "weak_students": weak_students,
                "state": state,
            }
        )
    items.sort(key=lambda item: (-item["attempts"], item["concept_id"]))
    return {
        "course_id": course_id,
        "total_concepts": len(items),
        "covered_concepts": sum(1 for item in items if item["attempts"]),
        "items": items,
    }


@router.get("/analytics/students")
async def analytics_students(
    request: Request,
    session: SessionDep,
    course_id: str = COURSE_ID,
    days: int | None = Query(default=None, ge=1, le=365),
) -> dict:
    """教师端学生名单：过滤教师账号，合并选择题、作业提交、子网训练与问答活跃度。"""
    require_teacher(current_account(request))
    cutoff = utcnow() - timedelta(days=days) if days is not None else None

    users = (await session.execute(select(User))).scalars().all()
    user_names = {row.user_key: row.display_name for row in users}
    teacher_keys = {row.user_key for row in users if row.role == "teacher"}

    attempt_stmt = select(Attempt).where(Attempt.course_id == course_id)
    sub_stmt = select(Submission).where(Submission.course_id == course_id)
    drill_stmt = select(SubnetDrillAttempt).where(SubnetDrillAttempt.course_id == course_id)
    run_stmt = select(Run).where(Run.course_id == course_id)
    if cutoff is not None:
        attempt_stmt = attempt_stmt.where(Attempt.created_at >= cutoff)
        sub_stmt = sub_stmt.where(Submission.submitted_at >= cutoff)
        drill_stmt = drill_stmt.where(SubnetDrillAttempt.created_at >= cutoff)
        run_stmt = run_stmt.where(Run.created_at >= cutoff)

    attempts = (await session.execute(attempt_stmt)).scalars().all()
    submissions = (await session.execute(sub_stmt)).scalars().all()
    drills = (await session.execute(drill_stmt)).scalars().all()
    runs = (await session.execute(run_stmt)).scalars().all()

    buckets: dict[str, dict[str, object]] = {}

    def ensure_bucket(user_key: str) -> dict[str, object]:
        return buckets.setdefault(
            user_key,
            {
                "attempts": 0,
                "correct": 0,
                "questions": set(),
                "submissions": 0,
                "drills": 0,
                "runs": 0,
                "last_at": None,
            },
        )

    def touch(bucket: dict[str, object], ts: datetime | None) -> None:
        last_at = bucket["last_at"]
        if ts and (last_at is None or ts > last_at):
            bucket["last_at"] = ts

    for attempt in attempts:
        if attempt.user_key in teacher_keys:
            continue
        bucket = ensure_bucket(attempt.user_key)
        bucket["attempts"] = int(bucket["attempts"]) + 1  # type: ignore[arg-type]
        if attempt.is_correct:
            bucket["correct"] = int(bucket["correct"]) + 1  # type: ignore[arg-type]
        questions = bucket["questions"]
        if isinstance(questions, set):
            questions.add(attempt.question_id)
        touch(bucket, attempt.created_at)

    for sub in submissions:
        if sub.user_key in teacher_keys:
            continue
        bucket = ensure_bucket(sub.user_key)
        bucket["submissions"] = int(bucket["submissions"]) + 1  # type: ignore[arg-type]
        touch(bucket, sub.submitted_at or sub.graded_at)

    for drill in drills:
        if drill.user_key in teacher_keys:
            continue
        bucket = ensure_bucket(drill.user_key)
        bucket["drills"] = int(bucket["drills"]) + 1  # type: ignore[arg-type]
        touch(bucket, drill.created_at)

    for run in runs:
        owner = _owner_of(run)
        if owner in teacher_keys:
            continue
        bucket = ensure_bucket(owner)
        bucket["runs"] = int(bucket["runs"]) + 1  # type: ignore[arg-type]
        touch(bucket, run.created_at)

    items = [
        {
            "user_key": user_key,
            "display_name": user_names.get(user_key, user_key),
            "attempts": int(bucket["attempts"]),  # type: ignore[arg-type]
            "correct": int(bucket["correct"]),  # type: ignore[arg-type]
            "rate": round(int(bucket["correct"]) * 100 / int(bucket["attempts"]))
            if int(bucket["attempts"])
            else 0,
            "questions": len(bucket["questions"]) if isinstance(bucket["questions"], set) else 0,
            "submissions": int(bucket["submissions"]),  # type: ignore[arg-type]
            "drills": int(bucket["drills"]),  # type: ignore[arg-type]
            "runs": int(bucket["runs"]),  # type: ignore[arg-type]
            "last_at": iso(bucket["last_at"]) if bucket["last_at"] else None,
        }
        for user_key, bucket in buckets.items()
    ]
    items.sort(
        key=lambda item: (
            -item["attempts"],
            -(item["submissions"] + item["drills"] + item["runs"]),
            item["user_key"],
        )
    )
    return {"course_id": course_id, "total": len(items), "items": items}


async def _attempt_stats(session: AsyncSession, user_key: str, course_id: str) -> dict:
    attempts = (
        await session.execute(
            select(Attempt).where(Attempt.course_id == course_id, Attempt.user_key == user_key)
        )
    ).scalars().all()
    total = len(attempts)
    correct = sum(1 for attempt in attempts if attempt.is_correct)
    return {
        "total": total,
        "correct": correct,
        "rate": round(correct * 100 / total) if total else 0,
    }


@router.post("/practice/attempts", status_code=201)
async def create_attempt(payload: AttemptIn, request: Request, session: SessionDep) -> dict:
    account = current_account(request)
    question = await session.get(Question, payload.question_id)
    if question is None or question.course_id != COURSE_ID:
        raise _fail(404, "QUESTION_NOT_FOUND", "题目不存在")
    summary = answer_summary(question.type, payload.answer, question.answer)
    if payload.dry_run:
        stats_key = payload.user_key or (account.user_key if account else "demo_user")
        stats = await _attempt_stats(session, stats_key, COURSE_ID)
        return {
            "attempt_id": f"preview_{new_id()[:8]}",
            "correct": summary["correct"],
            "given": summary["answer"],
            "expected": summary["expected"],
            "explanation": question.explanation,
            "source": question.source,
            "stats": stats,
            "dry_run": True,
        }
    user_key = ensure_owner(account, payload.user_key)
    attempt = Attempt(
        course_id=COURSE_ID,
        question_id=question.id,
        user_key=user_key,
        chapter_id=question.chapter_id,
        answer=summary["answer"] or "",
        is_correct=summary["correct"],
    )
    session.add(attempt)
    await session.commit()
    stats = await _attempt_stats(session, user_key, COURSE_ID)
    return {
        "attempt_id": attempt.id,
        "correct": summary["correct"],
        "given": summary["answer"],
        "expected": summary["expected"],
        "explanation": question.explanation,
        "source": question.source,
        "stats": stats,
    }


@router.get("/practice/attempts")
async def list_attempts(
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    rows = (
        await session.execute(
            select(Attempt)
            .where(Attempt.user_key == user_key)
            .order_by(Attempt.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    questions = {question.id: question for question in (await session.execute(select(Question))).scalars().all()}
    items = []
    for row in rows:
        question = questions.get(row.question_id)
        items.append(
            {
                "attempt_id": row.id,
                "question_id": row.question_id,
                "stem": question.stem if question else "题目已移除",
                "type": question.type if question else "single",
                "chapter_id": row.chapter_id,
                "answer": row.answer,
                "expected": question.answer if question else "",
                "correct": row.is_correct,
                "created_at": iso(row.created_at),
            }
        )
    return {"items": items}


@router.get("/practice/stats")
async def practice_stats(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    attempts = (
        await session.execute(
            select(Attempt).where(Attempt.course_id == course_id, Attempt.user_key == user_key)
        )
    ).scalars().all()
    questions = {question.id: question for question in (await session.execute(select(Question))).scalars().all()}
    chapters = (
        await session.execute(select(Chapter).where(Chapter.course_id == course_id))
    ).scalars().all()
    titles = {chapter.id: chapter.title for chapter in chapters}

    total = len(attempts)
    correct = sum(1 for attempt in attempts if attempt.is_correct)

    chapter_rows: dict[str, dict] = {}
    wrong_rows: dict[str, dict] = {}
    for attempt in attempts:
        bucket = chapter_rows.setdefault(
            attempt.chapter_id,
            {"chapter_id": attempt.chapter_id, "label": titles.get(attempt.chapter_id, "未挂章节"), "attempts": 0, "correct": 0},
        )
        bucket["attempts"] += 1
        if attempt.is_correct:
            bucket["correct"] += 1
        else:
            question = questions.get(attempt.question_id)
            row = wrong_rows.setdefault(
                attempt.question_id,
                {
                    "question_id": attempt.question_id,
                    "stem": question.stem if question else "题目已移除",
                    "chapter_id": attempt.chapter_id,
                    "wrong_count": 0,
                },
            )
            row["wrong_count"] += 1

    by_chapter = [
        {**row, "rate": round(row["correct"] * 100 / row["attempts"]) if row["attempts"] else 0}
        for row in chapter_rows.values()
    ]
    by_chapter.sort(key=lambda item: item["rate"])

    # 汇总该生作业完成与得分，供学习报告展示
    subs = (
        await session.execute(
            select(Submission).where(Submission.course_id == course_id, Submission.user_key == user_key)
        )
    ).scalars().all()
    graded_subs = [sub for sub in subs if sub.status == "graded" and sub.source != "pending"]
    pending_subs = [sub for sub in subs if sub.status != "graded" or sub.source == "pending"]
    asg_score = sum(sub.score for sub in graded_subs)
    asg_max = sum(sub.max_score for sub in graded_subs)

    return {
        "total": total,
        "correct": correct,
        "rate": round(correct * 100 / total) if total else 0,
        "by_chapter": by_chapter,
        "wrong_questions": sorted(wrong_rows.values(), key=lambda item: item["wrong_count"], reverse=True)[:8],
        "assignment_summary": {
            "submitted": len(subs),
            "graded": len(graded_subs),
            "pending": len(pending_subs),
            "total_score": asg_score,
            "total_max": asg_max,
            "avg_rate": round(asg_score * 100 / asg_max) if asg_max else 0,
        },
    }


@router.get("/practice/wrongbook")
async def practice_wrongbook(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
    limit: int = Query(30, ge=1, le=100),
) -> dict:
    """错题本：只保留「最近一次作答仍是错」的题，重做对了自动移出。"""
    attempts = (
        await session.execute(
            select(Attempt)
            .where(Attempt.course_id == course_id, Attempt.user_key == user_key)
            .order_by(Attempt.created_at)
        )
    ).scalars().all()
    questions = {
        question.id: question
        for question in (await session.execute(select(Question).where(Question.course_id == course_id))).scalars().all()
    }
    concepts = {
        concept.id: concept
        for concept in (await session.execute(select(Concept).where(Concept.course_id == course_id))).scalars().all()
    }
    chapters = {
        chapter.id: chapter
        for chapter in (
            await session.execute(
                select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.sort_order)
            )
        ).scalars().all()
    }

    latest: dict[str, Attempt] = {}
    wrong_count: dict[str, int] = {}
    total_count: dict[str, int] = {}
    for attempt in attempts:
        latest[attempt.question_id] = attempt
        total_count[attempt.question_id] = total_count.get(attempt.question_id, 0) + 1
        if not attempt.is_correct:
            wrong_count[attempt.question_id] = wrong_count.get(attempt.question_id, 0) + 1

    items = []
    solved_items = []
    for question_id, attempt in latest.items():
        question = questions.get(question_id)
        if question is None:
            continue
        concept = concepts.get(question.concept_id or "")
        chapter = chapters.get(question.chapter_id)
        entry = {
            "question_id": question.id,
            "stem": question.stem,
            "type": question.type,
            "options": question.options or [],
            "image_url": question.image_url,
            "concept_id": question.concept_id,
            "concept_title": concept.title if concept else "未挂知识点",
            "chapter_id": question.chapter_id,
            "chapter_title": chapter.title if chapter else "未挂章节",
            "wrong": wrong_count.get(question_id, 0),
            "attempts": total_count.get(question_id, 0),
            "last_answer": attempt.answer,
            "expected": question.answer,
            "explanation": question.explanation,
            "source": question.source,
            "last_wrong_at": iso(attempt.created_at),
        }
        if not attempt.is_correct:
            items.append(entry)
        elif wrong_count.get(question_id):
            solved_items.append({**entry, "solved_at": iso(attempt.created_at)})

    # 错得多的优先；同次数时最近错的排前面（此前是升序，实际把最早错的顶上来）
    items.sort(key=lambda item: (item["wrong"], item["last_wrong_at"] or ""), reverse=True)
    solved_items.sort(key=lambda item: item.get("solved_at") or "", reverse=True)

    groups: dict[str, dict] = {}
    for item in items:
        bucket = groups.setdefault(
            item["concept_id"] or "",
            {
                "concept_id": item["concept_id"],
                "title": item["concept_title"],
                "chapter_title": item["chapter_title"],
                "wrong": 0,
                "items": [],
            },
        )
        bucket["wrong"] = int(bucket["wrong"]) + 1
        bucket["items"].append(item)

    ordered_groups = sorted(groups.values(), key=lambda group: (-int(group["wrong"]), group["title"]))
    return {
        "user_key": user_key,
        "unresolved": len(items),
        "solved": len(solved_items),
        "concepts_affected": len(ordered_groups),
        "groups": ordered_groups,
        "items": items[:limit],
        "solved_items": solved_items[:limit],
    }


@router.get("/learning/trend")
async def learning_trend(
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
    course_id: str = COURSE_ID,
    days: int = Query(14, ge=7, le=60),
) -> dict:
    """按课程本地日期统计作答与正确率，并固定给出近 7 天 vs 前 7 天对比。"""
    attempts = (
        await session.execute(
            select(Attempt).where(Attempt.course_id == course_id, Attempt.user_key == user_key)
        )
    ).scalars().all()
    drills = (
        await session.execute(
            select(SubnetDrillAttempt).where(
                SubnetDrillAttempt.course_id == course_id, SubnetDrillAttempt.user_key == user_key
            )
        )
    ).scalars().all()
    today = local_today(settings.app_timezone)
    by_day: dict[str, dict[str, int]] = {}
    for attempt in attempts:
        if not attempt.created_at:
            continue
        day = local_date(attempt.created_at, settings.app_timezone).isoformat()
        bucket = by_day.setdefault(day, {"attempts": 0, "correct": 0})
        bucket["attempts"] += 1
        if attempt.is_correct:
            bucket["correct"] += 1
    for drill in drills:
        if not drill.created_at:
            continue
        day = local_date(drill.created_at, settings.app_timezone).isoformat()
        bucket = by_day.setdefault(day, {"attempts": 0, "correct": 0})
        bucket["attempts"] += 1
        if drill.is_correct:
            bucket["correct"] += 1

    def make_day(offset: int) -> dict:
        day = (today - timedelta(days=offset)).isoformat()
        bucket = by_day.get(day, {"attempts": 0, "correct": 0})
        return {
            "date": day,
            "attempts": bucket["attempts"],
            "correct": bucket["correct"],
            "rate": round(bucket["correct"] * 100 / bucket["attempts"]) if bucket["attempts"] else 0,
        }

    items = [make_day(offset) for offset in range(days - 1, -1, -1)]
    last_14 = [make_day(offset) for offset in range(13, -1, -1)]

    def summarize(rows: list[dict]) -> dict:
        total = sum(row["attempts"] for row in rows)
        correct = sum(row["correct"] for row in rows)
        return {
            "attempts": total,
            "correct": correct,
            "rate": round(correct * 100 / total) if total else 0,
            "days": sum(1 for row in rows if row["attempts"]),
        }

    this_week = summarize(last_14[-7:])
    last_week = summarize(last_14[:7])
    return {
        "user_key": user_key,
        "days": days,
        "items": items,
        "this_week": this_week,
        "last_week": last_week,
        "rate_delta": this_week["rate"] - last_week["rate"],
        "attempt_delta": this_week["attempts"] - last_week["attempts"],
    }


class PlanPreferenceIn(BaseModel):
    daily_minutes: int = Field(default=45, ge=15, le=180)
    focus_chapter_id: str | None = Field(default=None, max_length=36)
    skipped_concepts: list[str] = Field(default_factory=list)
    user_key: str | None = Field(default=None, max_length=64)


def _pref_payload(pref: UserPlanPreference | None, user_key: str) -> dict:
    return {
        "user_key": user_key,
        "daily_minutes": pref.daily_minutes if pref else 45,
        "focus_chapter_id": pref.focus_chapter_id if pref else None,
        "skipped_concepts": list(pref.skipped_concepts or []) if pref else [],
    }


@router.get("/learning/preferences")
async def get_plan_preferences(
    session: SessionDep,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    pref = await session.get(UserPlanPreference, user_key)
    return _pref_payload(pref, user_key)


@router.put("/learning/preferences")
async def update_plan_preferences(
    payload: PlanPreferenceIn,
    request: Request,
    session: SessionDep,
) -> dict:
    user_key = ensure_owner(current_account(request), payload.user_key)
    cleaned_skips = list(dict.fromkeys(str(item).strip() for item in payload.skipped_concepts if str(item).strip()))[:30]
    pref = await session.get(UserPlanPreference, user_key)
    if pref is None:
        pref = UserPlanPreference(
            user_key=user_key,
            course_id=COURSE_ID,
            daily_minutes=payload.daily_minutes,
            focus_chapter_id=(payload.focus_chapter_id or "").strip() or None,
            skipped_concepts=cleaned_skips,
        )
        session.add(pref)
    else:
        pref.daily_minutes = payload.daily_minutes
        pref.focus_chapter_id = (payload.focus_chapter_id or "").strip() or None
        pref.skipped_concepts = cleaned_skips
    await session.commit()
    return _pref_payload(pref, user_key)


@router.get("/learning/next")
async def learning_next(
    session: SessionDep,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
    limit: int | None = Query(default=None, ge=1, le=12),
) -> dict:
    """按掌握度、先修关系与个人计划偏好给出「下一步做什么」。"""
    profile = await build_profile(session, user_key, course_id)
    pref = await session.get(UserPlanPreference, user_key)
    skipped_set = set(pref.skipped_concepts or []) if pref else set()
    focus_chapter = pref.focus_chapter_id if pref else None
    budget_minutes = pref.daily_minutes if pref else 45
    week_cap = limit if limit is not None else max(3, min(10, budget_minutes // 10))
    candidate_cap = limit if limit is not None else week_cap + 4
    chapters = {
        chapter.id: chapter
        for chapter in (
            await session.execute(
                select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.sort_order)
            )
        ).scalars().all()
    }
    edges = (
        await session.execute(
            select(ConceptEdge).where(
                ConceptEdge.course_id == course_id, ConceptEdge.kind == "prerequisite"
            )
        )
    ).scalars().all()
    prereq: dict[str, list[str]] = {}
    for edge in edges:
        prereq.setdefault(edge.target_id, []).append(edge.source_id)
    concepts = {item["concept_id"]: item for item in profile["concepts"]}

    def make_task(item: dict, reason: str, action: str | None = None) -> dict:
        chapter = chapters.get(item["chapter_id"] or "")
        return {
            "concept_id": item["concept_id"],
            "title": item["title"],
            "chapter_id": item["chapter_id"],
            "chapter_title": chapter.title if chapter else "未挂章节",
            "state": item["state"],
            "rate": item["rate"],
            "attempts": item["attempts"],
            "action": action
            or {"weak": "review", "no_data": "learn", "normal": "practice"}[item["state"]],
            "reason": reason,
            "minutes": {"weak": 15, "no_data": 12, "normal": 10}[item["state"]],
        }

    def reason_for(item: dict) -> str:
        if item["state"] == "weak":
            return f"正确率 {item['rate']}%"
        if item["state"] == "no_data":
            return "还没练过"
        return f"正确率 {item['rate']}%"

    # 作业节点：未提交的按截止时间排最前，已批低分的转成概念补练
    now = utcnow()
    assignments = (
        await session.execute(select(Assignment).where(Assignment.course_id == course_id))
    ).scalars().all()
    items_by_assignment: dict[str, list[AssignmentItem]] = {}
    if assignments:
        for row in (
            await session.execute(
                select(AssignmentItem).where(
                    AssignmentItem.assignment_id.in_([assignment.id for assignment in assignments])
                )
            )
        ).scalars().all():
            items_by_assignment.setdefault(row.assignment_id, []).append(row)

    subs = (
        await session.execute(
            select(Submission).where(Submission.course_id == course_id, Submission.user_key == user_key)
        )
    ).scalars().all()
    subs_by_assignment = {sub.assignment_id: sub for sub in subs}
    sub_rows_by_submission: dict[str, list[SubmissionItem]] = {}
    if subs:
        for row in (
            await session.execute(
                select(SubmissionItem).where(
                    SubmissionItem.submission_id.in_([sub.id for sub in subs])
                )
            )
        ).scalars().all():
            sub_rows_by_submission.setdefault(row.submission_id, []).append(row)

    assignment_tasks: list[dict] = []
    for assignment in assignments:
        if assignment.status != "published":
            continue
        item_rows = items_by_assignment.get(assignment.id, [])
        mine = subs_by_assignment.get(assignment.id)

        if mine is None:
            overdue = bool(assignment.due_at and assignment.due_at < now)
            soon = bool(assignment.due_at and assignment.due_at - now <= timedelta(days=7))
            if assignment.due_at and not (overdue or soon):
                continue
            if not assignment.due_at:
                reason = "未提交"
            elif overdue:
                reason = "已逾期 · 未提交"
            else:
                due_day = local_date(assignment.due_at, settings.app_timezone)
                days_left = (due_day - local_today(settings.app_timezone)).days
                if days_left <= 0:
                    reason = "今天截止 · 未提交"
                elif days_left == 1:
                    reason = "明天截止 · 未提交"
                else:
                    reason = f"{due_day.month} 月 {due_day.day} 日截止 · 未提交"
            assignment_tasks.append(
                {
                    "kind": "assignment",
                    "assignment_id": assignment.id,
                    "concept_id": None,
                    "title": assignment.title,
                    "chapter_id": assignment.chapter_id,
                    "chapter_title": chapters.get(assignment.chapter_id or "").title
                    if chapters.get(assignment.chapter_id or "")
                    else "作业",
                    "state": "todo",
                    "rate": 0,
                    "attempts": 0,
                    "action": "submit",
                    "reason": reason,
                    "minutes": min(30, max(10, len(item_rows) * 5)),
                    "due_at": iso(assignment.due_at),
                    "priority": 0,
                    "overdue": overdue,
                }
            )
            continue

        if mine.status != "graded" or not mine.max_score or mine.source == "pending":
            continue
        sub_rows = sub_rows_by_submission.get(mine.id, [])
        graded_rows = [row for row in sub_rows if row.source != "pending"]
        if not graded_rows:
            continue
        graded_max = sum(row.max_score for row in graded_rows)
        graded_score = sum(row.score for row in graded_rows)
        rate = round(graded_score * 100 / graded_max) if graded_max else 0
        if rate >= 60:
            continue

        items_map = {row.id: row for row in item_rows}
        weak_concepts: list[str] = []
        for sub_row in graded_rows:
            item = items_map.get(sub_row.item_id)
            if not item or not item.concept_id:
                continue
            if sub_row.max_score and sub_row.score * 100 / sub_row.max_score < 60:
                weak_concepts.append(item.concept_id)
        for concept_id in list(dict.fromkeys(weak_concepts))[:2]:
            concept = concepts.get(concept_id)
            if concept is None or concept_id in skipped_set:
                continue
            assignment_tasks.append(
                {
                    "kind": "concept",
                    "assignment_id": assignment.id,
                    "concept_id": concept_id,
                    "title": concept["title"],
                    "chapter_id": concept.get("chapter_id"),
                    "chapter_title": chapters.get(concept.get("chapter_id") or "").title
                    if chapters.get(concept.get("chapter_id") or "")
                    else "作业",
                    "state": concept["state"],
                    "rate": concept["rate"],
                    "attempts": concept["attempts"],
                    "action": "practice",
                    "reason": f"《{assignment.title}》得分率 {rate}% · 补练",
                    "minutes": 15,
                    "due_at": None,
                    "priority": 1,
                    "overdue": False,
                }
            )

    order = {"weak": 0, "no_data": 1, "normal": 2}
    candidates = sorted(
        (
            item
            for item in profile["concepts"]
            if item["state"] in order and item["concept_id"] not in skipped_set
        ),
        key=lambda item: (
            0 if focus_chapter and item.get("chapter_id") == focus_chapter else 1,
            order[item["state"]],
            item["rate"],
            -item["attempts"],
        ),
    )

    tasks: list[dict] = []
    picked: set[str] = {
        str(task["concept_id"]) for task in assignment_tasks if task.get("concept_id")
    }

    def push(entry: dict, reason: str, action: str | None = None) -> bool:
        """按 candidate_cap 收口：先修与后继共用额度，且不重复放入已选概念。"""
        if len(tasks) >= candidate_cap:
            return False
        tasks.append(make_task(entry, reason, action))
        picked.add(entry["concept_id"])
        return True

    for item in candidates:
        if len(tasks) >= candidate_cap:
            break
        if item["concept_id"] in picked:
            continue
        # 先修没掌握且未被用户暂缓时，把它排到前面（支持多先修概念）
        blocked = False
        for source_id in prereq.get(item["concept_id"], []):
            source = concepts.get(source_id)
            if (
                source
                and source["state"] in ("weak", "no_data")
                and source["concept_id"] not in picked
                and source["concept_id"] not in skipped_set
            ):
                if not push(
                    source,
                    f"「{item['title']}」的先修",
                    action="review" if source["state"] == "weak" else "learn",
                ):
                    blocked = True
                    break
        if blocked:
            break
        if not push(item, reason_for(item)):
            break

    recent = (
        await session.execute(
            select(func.count(Attempt.id)).where(
                Attempt.course_id == course_id,
                Attempt.user_key == user_key,
                Attempt.created_at >= utcnow() - timedelta(days=7),
            )
        )
    ).scalar_one()

    chapter_rows = []
    for chapter in chapters.values():
        own = [item for item in profile["concepts"] if item["chapter_id"] == chapter.id]
        attempts = sum(item["attempts"] for item in own)
        correct = sum(item["correct"] for item in own)
        chapter_rows.append(
            {
                "chapter_id": chapter.id,
                "title": chapter.title,
                "concepts": len(own),
                "covered": sum(1 for item in own if item["attempts"]),
                "attempts": attempts,
                "rate": round(correct * 100 / attempts) if attempts else 0,
            }
        )
    chapter_rows.sort(key=lambda row: row["chapter_id"])

    all_items = profile["concepts"]
    for task in tasks:
        task.setdefault("kind", "concept")
        task.setdefault("priority", {"weak": 2, "no_data": 3, "normal": 4}.get(task["state"], 4))
        task.setdefault("due_at", None)
        task.setdefault("assignment_id", None)
        task.setdefault("overdue", False)

    # 概念任务保留原有生成顺序（其中已含先修优先与 state 优先），作业任务整体排在前面
    assignment_tasks.sort(key=lambda task: (task["priority"], task.get("due_at") or "9999"))
    ordered = assignment_tasks + tasks

    week: list[dict] = []
    minutes = 0
    rest_index = len(ordered)
    for index, task in enumerate(ordered):
        if len(week) >= week_cap:
            rest_index = index
            break
        if week and minutes + task["minutes"] > budget_minutes:
            rest_index = index
            break
        week.append(task)
        minutes += task["minutes"]
    rest = ordered[rest_index : rest_index + 4]

    if week and week[0]["kind"] == "assignment":
        goal = f"先把《{week[0]['title']}》交掉"
        if len(week) > 1:
            goal += f"，再补{week[1]['title']}"
    elif week:
        goal = f"先补{week[0]['title']}"
    else:
        goal = "暂无待办"

    return {
        "user_key": user_key,
        "summary": {
            # 注意：profile 里的 weak/untried/strong 已按注入上限截断，这里要按全量明细统计
            "weak": sum(1 for item in all_items if item["state"] == "weak"),
            "untried": sum(1 for item in all_items if not item["attempts"]),
            "mastered": sum(1 for item in all_items if item["state"] == "mastered"),
            "covered": profile["covered"],
            "accuracy": profile["accuracy"],
            "total": len(all_items),
        },
        "recent_attempts": int(recent),
        "tasks": week,
        "stages": [
            {
                "key": "this_week",
                "title": "本周",
                "goal": goal[:48],
                "minutes": minutes,
                "tasks": week,
            },
            {
                "key": "next",
                "title": "接下来",
                "goal": "",
                "minutes": sum(task["minutes"] for task in rest),
                "tasks": rest,
            },
        ],
        "preferences": _pref_payload(pref, user_key),
        "chapters": chapter_rows,
    }


class AssignmentItemIn(BaseModel):
    type: str = "short"
    stem: str = Field(min_length=1, max_length=4000)
    reference: str = Field(default="", max_length=4000)
    rubric: list[dict] = Field(default_factory=list)
    score: int = Field(default=10, ge=1, le=100)
    concept_id: str | None = Field(default=None, max_length=36)
    difficulty: str = "medium"


class AssignmentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    chapter_id: str | None = Field(default=None, max_length=36)
    due_at: str | None = None
    status: str = "published"
    items: list[AssignmentItemIn]


class SubmissionCreate(BaseModel):
    items: list[dict] = Field(default_factory=list)


class AssignmentPatch(BaseModel):
    """修改作业元信息；草稿态或尚无学生提交时也允许编辑题目与评分要点。"""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    chapter_id: str | None = Field(default=None, max_length=36)
    due_at: str | None = None
    status: str | None = None
    items: list[AssignmentItemIn] | None = None


class SubmissionItemPatch(BaseModel):
    score: int | None = Field(default=None, ge=0, le=100)
    feedback: str | None = Field(default=None, max_length=200)


class SubmissionPatch(BaseModel):
    overall_comment: str = Field(min_length=0, max_length=300)


def _parse_due(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _fail(400, "INVALID_DUE_AT", "截止时间格式应为 ISO 8601") from exc
    if parsed.tzinfo is None:
        # 前端 datetime-local 没有时区，语义是教师本地时间
        parsed = parsed.replace(tzinfo=datetime.now(UTC).astimezone().tzinfo)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _validate_items(items: list[AssignmentItemIn]) -> list[dict]:
    if not items:
        raise _fail(400, "EMPTY_ASSIGNMENT", "作业至少需要一道题")
    validated: list[dict] = []
    for index, item in enumerate(items, start=1):
        if item.type not in ("short", "calc"):
            raise _fail(400, "INVALID_ITEM_TYPE", f"第 {index} 题类型只能是 short 或 calc")
        rubric = [
            {"text": str(entry.get("text", "")).strip(), "score": int(entry.get("score", 0))}
            for entry in item.rubric
            if isinstance(entry, dict)
        ]
        rubric = [entry for entry in rubric if entry["text"] and entry["score"] > 0]
        if not rubric:
            rubric = [{"text": item.reference.strip() or "完整作答", "score": item.score}]
        if sum(entry["score"] for entry in rubric) != item.score:
            raise _fail(400, "INVALID_RUBRIC", f"第 {index} 题评分要点合计应等于 {item.score} 分")
        validated.append(
            {
                "ordinal": index,
                "type": item.type,
                "stem": item.stem.strip(),
                "reference": item.reference.strip(),
                "rubric": rubric,
                "score": item.score,
                "concept_id": item.concept_id,
                "difficulty": item.difficulty,
            }
        )
    return validated


def _item_payload(row: AssignmentItem, teacher: bool) -> dict:
    payload = {
        "id": row.id,
        "ordinal": row.ordinal,
        "type": row.type,
        "stem": row.stem,
        "score": row.score,
        "concept_id": row.concept_id,
        "difficulty": row.difficulty,
    }
    if teacher:
        payload["reference"] = row.reference
        payload["rubric"] = row.rubric or []
    return payload


async def _load_assignment(session: AsyncSession, assignment_id: str) -> tuple[Assignment, list[AssignmentItem]]:
    assignment = await session.get(Assignment, assignment_id)
    if assignment is None:
        raise _fail(404, "ASSIGNMENT_NOT_FOUND", "作业不存在")
    items = (
        await session.execute(
            select(AssignmentItem)
            .where(AssignmentItem.assignment_id == assignment_id)
            .order_by(AssignmentItem.ordinal)
        )
    ).scalars().all()
    return assignment, list(items)


def _summarize_source(sources: list[str]) -> str:
    unique = set(sources)
    if not unique:
        return "rule"
    if "teacher" in unique:
        return "teacher"
    if unique == {"pending"}:
        return "pending"
    if unique <= {"llm", "vision"}:
        return "vision" if "vision" in unique else "llm"
    if unique == {"rule"}:
        return "rule"
    return "mixed"


def _is_auto_overall_comment(comment: str) -> bool:
    """判断总评是否仍为系统自动模板，避免教师改小题分时把刚写的手工总评冲掉。"""
    text = (comment or "").strip()
    if not text:
        return True
    if text.startswith(("得分 ", "已评部分得分 ")):
        return True
    if text.startswith("共 ") and text.endswith("待教师人工批改"):
        return True
    return False


def _overall_comment(
    score: int,
    max_score: int,
    review_count: int,
    total: int,
    pending_count: int = 0,
    graded_max_score: int | None = None,
) -> str:
    if pending_count and pending_count >= total:
        return f"共 {total} 题已收到作答照片，待教师人工批改"
    if pending_count:
        denom = graded_max_score if graded_max_score is not None else max_score
        text = f"已评部分得分 {score}/{denom}，另有 {pending_count} 题待教师复核"
        return text[:80]
    rate = round(score * 100 / max_score) if max_score else 0
    text = f"得分 {score}/{max_score}（{rate}%）"
    if review_count:
        text += f"，{review_count}/{total} 题待复核"
    return text[:80]


async def _persist_grade(
    session: AsyncSession,
    submission: Submission,
    items: list[AssignmentItem],
    answers: dict[str, str],
    images: dict[str, list[Path]] | None,
    results: list[dict],
) -> None:
    await session.execute(delete(SubmissionItem).where(SubmissionItem.submission_id == submission.id))
    images = images or {}
    for item, result in zip(items, results):
        paths = images.get(item.id, [])
        session.add(
            SubmissionItem(
                id=new_id(),
                submission_id=submission.id,
                item_id=item.id,
                answer_text=answers.get(item.id, ""),
                score=result["score"],
                max_score=item.score,
                verdict=result["verdict"],
                feedback=result.get("feedback", ""),
                points=result.get("points", []),
                source=result.get("source", "rule"),
                needs_review=bool(result.get("needs_review")),
                image_paths=json.dumps(
                    [f"/media/{p.relative_to(MEDIA_ROOT).as_posix()}" for p in paths]
                ),
            )
        )
    submission.score = sum(int(result["score"]) for result in results)
    submission.max_score = sum(item.score for item in items)
    submission.source = _summarize_source([result.get("source", "rule") for result in results])
    submission.status = "graded"
    submission.graded_at = utcnow()
    pending_count = sum(1 for result in results if result.get("source") == "pending")
    graded_max = sum(
        item.score for item, result in zip(items, results) if result.get("source") != "pending"
    )
    submission.overall_comment = _overall_comment(
        submission.score,
        submission.max_score,
        sum(1 for result in results if result.get("needs_review")),
        len(results),
        pending_count=pending_count,
        graded_max_score=graded_max,
    )


async def _grade_all(
    items: list[AssignmentItem],
    answers: dict[str, str],
    images: dict[str, list[Path]] | None = None,
) -> list[dict]:
    """单份作业内按 3 路并发批改；每题独立超时与兜底，绝不因单题超时丢弃其余已批结果。"""
    semaphore = asyncio.Semaphore(3)
    images = images or {}

    async def one(item: AssignmentItem) -> dict:
        data = {
            "type": item.type,
            "stem": item.stem,
            "reference": item.reference,
            "rubric": item.rubric or [],
            "score": item.score,
        }
        item_images = images.get(item.id)
        item_timeout = 65 if item_images else 45
        async with semaphore:
            try:
                return await asyncio.wait_for(
                    grade_item(data, answers.get(item.id, ""), item_images), timeout=item_timeout
                )
            except Exception:  # noqa: BLE001
                if item_images and not answers.get(item.id, "").strip():
                    pending = pending_result(data)
                    pending["feedback"] = "已收到作答照片，自动批改超时，待教师复核"
                    return pending
                fallback = rule_grade(data, answers.get(item.id, ""))
                fallback["fallback"] = True
                if item_images:
                    fallback["needs_review"] = True
                return fallback

    return list(await asyncio.gather(*(one(item) for item in items)))


async def _grade_submission_bg(
    submission_id: str,
    assignment_id: str,
    answers: dict[str, str],
    images: dict[str, list[Path]],
) -> None:
    """后台异步批改作业，避免多图视觉批改长时间占住 HTTP 连接触发反代 504。"""
    try:
        async with AsyncSessionLocal() as session:
            submission = await session.get(Submission, submission_id)
            if submission is None:
                return
            _, items = await _load_assignment(session, assignment_id)
            results = await _grade_all(items, answers, images)
            await _persist_grade(session, submission, items, answers, images, results)
            await session.commit()
    except Exception:  # noqa: BLE001
        async with AsyncSessionLocal() as session:
            submission = await session.get(Submission, submission_id)
            if submission is not None and submission.status == "grading":
                submission.status = "failed"
                submission.error_code = "GRADE_FAILED"
                await session.commit()


def _image_urls(raw: str) -> list[str]:
    """只回传 /media/uploads 下的地址，避免把历史脏数据直接塞给前端。"""
    try:
        data = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [
        str(item)
        for item in data
        if isinstance(item, str) and item.startswith("/media/uploads/")
    ][:MAX_IMAGES_PER_ITEM]


async def _submission_payload(session: AsyncSession, submission: Submission) -> dict:
    rows = (
        await session.execute(
            select(SubmissionItem).where(SubmissionItem.submission_id == submission.id)
        )
    ).scalars().all()
    item_rows = {
        row.id: row
        for row in (
            await session.execute(
                select(AssignmentItem).where(AssignmentItem.assignment_id == submission.assignment_id)
            )
        ).scalars().all()
    }
    ordered = sorted(rows, key=lambda row: item_rows.get(row.item_id).ordinal if row.item_id in item_rows else 0)
    concept_ids = {
        item.concept_id for item in item_rows.values() if item.concept_id
    }
    concept_titles: dict[str, str] = {}
    if concept_ids:
        concept_titles = {
            row.id: row.title
            for row in (
                await session.execute(select(Concept).where(Concept.id.in_(concept_ids)))
            ).scalars().all()
        }
    profile = await _user_profile(session, submission.user_key)
    pending_count = sum(1 for row in ordered if row.source == "pending")
    graded_max_score = sum(row.max_score for row in ordered if row.source != "pending")
    return {
        "submission_id": submission.id,
        "assignment_id": submission.assignment_id,
        "user_key": submission.user_key,
        "display_name": profile["display_name"],
        "status": submission.status,
        "score": submission.score,
        "max_score": submission.max_score,
        "graded_max_score": graded_max_score,
        "pending_count": pending_count,
        "source": submission.source,
        "overall_comment": submission.overall_comment,
        "error_code": submission.error_code,
        "submitted_at": iso(submission.submitted_at),
        "graded_at": iso(submission.graded_at),
        "items": [
            {
                "item_id": row.item_id,
                "ordinal": item_rows[row.item_id].ordinal if row.item_id in item_rows else 0,
                "type": item_rows[row.item_id].type if row.item_id in item_rows else "",
                "stem": item_rows[row.item_id].stem if row.item_id in item_rows else "",
                "concept_id": item_rows[row.item_id].concept_id if row.item_id in item_rows else None,
                "concept_title": concept_titles.get(item_rows[row.item_id].concept_id or "", "")
                if row.item_id in item_rows
                else "",
                "answer": row.answer_text,
                "score": row.score,
                "max_score": row.max_score,
                "verdict": row.verdict,
                "feedback": row.feedback,
                "points": row.points or [],
                "source": row.source,
                "needs_review": row.needs_review,
                "image_urls": _image_urls(row.image_paths),
            }
            for row in ordered
        ],
    }


async def _create_assignment(
    session: AsyncSession,
    *,
    title: str,
    description: str,
    chapter_id: str | None,
    due_at: datetime | None,
    status: str,
    items: list[dict],
    created_by: str,
    source_filename: str = "",
) -> Assignment:
    if status not in ("draft", "published", "closed"):
        raise _fail(400, "INVALID_STATUS", "作业状态只能是 draft / published / closed")
    assignment = Assignment(
        id=new_id(),
        course_id=COURSE_ID,
        chapter_id=chapter_id,
        title=title.strip(),
        description=description.strip(),
        due_at=due_at,
        total_score=sum(item["score"] for item in items),
        status=status,
        created_by=created_by,
        source_filename=source_filename,
    )
    session.add(assignment)
    await session.flush()
    for item in items:
        session.add(
            AssignmentItem(
                id=new_id(),
                assignment_id=assignment.id,
                ordinal=item["ordinal"],
                type=item["type"],
                stem=item["stem"],
                reference=item["reference"],
                rubric=item["rubric"],
                score=item["score"],
                concept_id=item.get("concept_id"),
                difficulty=item.get("difficulty", "medium"),
            )
        )
    return assignment


@router.post("/uploads/images", status_code=201)
async def upload_answer_image(
    request: Request,
    file: UploadFile = File(...),
    user_key: str = Depends(scoped_user_key),
) -> dict:
    """作答照片落盘：流式限流防内存撑爆，过滤浏览器/视觉模型不兼容的 HEIC 原图。"""
    content_type = (file.content_type or "").lower().split(";")[0].strip()
    filename_lower = (file.filename or "").lower()
    if content_type in HEIC_TYPES or filename_lower.endswith((".heic", ".heif")):
        raise _fail(
            400,
            "UNSUPPORTED_IMAGE_TYPE",
            "暂不支持 iPhone HEIC 原图，请在手机相机设置或相册中转为 JPG / PNG / WebP 后上传",
        )
    ext = UPLOAD_TYPES.get(content_type)
    if not ext:
        raise _fail(400, "UNSUPPORTED_IMAGE_TYPE", "只支持 JPG / PNG / WebP 图片")
    limit = settings.max_upload_bytes
    data = await file.read(limit + 1)
    if not data:
        raise _fail(400, "EMPTY_FILE", "图片内容为空")
    if len(data) > limit:
        limit_mb = limit // (1024 * 1024)
        raise _fail(413, "FILE_TOO_LARGE", f"单张图片不能超过 {limit_mb} MB")
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now(UTC).strftime('%Y%m%d')}-{uuid.uuid4().hex[:16]}{ext}"
    (UPLOAD_ROOT / name).write_bytes(data)
    url = f"/media/uploads/{name}"
    return {"path": url, "url": url, "size": len(data), "user_key": user_key}


@router.get("/assignments")
async def list_assignments(
    session: SessionDep,
    request: Request,
    course_id: str = COURSE_ID,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    teacher = _is_teacher(request)
    assignments = (
        await session.execute(
            select(Assignment).where(Assignment.course_id == course_id).order_by(Assignment.created_at.desc())
        )
    ).scalars().all()
    if not assignments:
        return {"items": [], "pending": 0}

    chapters = {
        row.id: row.title
        for row in (await session.execute(select(Chapter).where(Chapter.course_id == course_id))).scalars().all()
    }
    item_counts: dict[str, int] = {}
    for assignment_id, count in (
        await session.execute(
            select(AssignmentItem.assignment_id, func.count(AssignmentItem.id))
            .where(AssignmentItem.assignment_id.in_([row.id for row in assignments]))
            .group_by(AssignmentItem.assignment_id)
        )
    ).all():
        item_counts[assignment_id] = int(count)

    submissions = (
        await session.execute(select(Submission).where(Submission.course_id == course_id))
    ).scalars().all()

    rows: list[dict] = []
    pending = 0
    for assignment in assignments:
        if not teacher and assignment.status == "draft":
            # 草稿只对教师可见
            continue
        row = {
            "id": assignment.id,
            "title": assignment.title,
            "description": assignment.description,
            "chapter_id": assignment.chapter_id,
            "chapter_title": chapters.get(assignment.chapter_id or "", ""),
            "due_at": iso(assignment.due_at),
            "status": assignment.status,
            "item_count": item_counts.get(assignment.id, 0),
            "total_score": assignment.total_score,
            "source_filename": assignment.source_filename,
        }
        if teacher:
            own = [sub for sub in submissions if sub.assignment_id == assignment.id]
            graded = [sub for sub in own if sub.status == "graded" and sub.source != "pending"]
            row.update(
                {
                    "submitted_count": len(own),
                    "graded_count": len(graded),
                    "ungraded_count": len(own) - len(graded),
                    "avg_score": round(sum(sub.score for sub in graded) / len(graded)) if graded else None,
                }
            )
        else:
            mine = next((sub for sub in submissions if sub.assignment_id == assignment.id and sub.user_key == user_key), None)
            is_all_pending = bool(mine and mine.source == "pending")
            row.update(
                {
                    "my_status": ("pending" if is_all_pending else mine.status) if mine else "todo",
                    "my_score": mine.score if (mine and mine.status == "graded" and not is_all_pending) else None,
                    "my_source": mine.source if mine else None,
                    "submission_id": mine.id if mine else None,
                }
            )
            if mine is None and assignment.status == "published":
                pending += 1
        rows.append(row)
    return {"items": rows, "pending": pending}


@router.post("/assignments", status_code=201)
async def create_assignment(
    payload: AssignmentCreate,
    session: SessionDep,
    request: Request,
) -> dict:
    _require_teacher_request(request)
    items = _validate_items(payload.items)
    account = current_account(request)
    assignment = await _create_assignment(
        session,
        title=payload.title,
        description=payload.description,
        chapter_id=payload.chapter_id,
        due_at=_parse_due(payload.due_at),
        status=payload.status,
        items=items,
        created_by=account.user_key if account else "teacher",
    )
    await session.commit()
    return {"id": assignment.id, "item_count": len(items), "total_score": assignment.total_score}


@router.post("/assignments/import", status_code=201)
async def import_assignment(
    session: SessionDep,
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    due_at: str | None = Form(default=None),
    chapter_id: str | None = Form(default=None),
    status: str = Form(default="published"),
) -> dict:
    _require_teacher_request(request)
    filename = (file.filename or "").lower()
    if not filename.endswith((".md", ".txt")):
        raise _fail(400, "UNSUPPORTED_FILE", "只支持 .md 或 .txt")
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise _fail(413, "FILE_TOO_LARGE", "作业文件不能超过 2 MB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _fail(400, "INVALID_ENCODING", "文件需要 UTF-8 编码") from exc

    try:
        parsed = parse_assignment_text(text)
    except AssignmentImportError as exc:
        raise _fail(400, "IMPORT_PARSE_FAILED", f"第 {exc.line} 行：{exc.message}") from exc

    try:
        validated = _validate_items([AssignmentItemIn(**item) for item in parsed["items"]])
    except ValidationError as exc:
        raise _fail(400, "IMPORT_PARSE_FAILED", "导入题目格式或分值超出允许范围，请检查 Markdown 内容") from exc
    account = current_account(request)
    assignment = await _create_assignment(
        session,
        title=(title or parsed["title"]),
        description="",
        chapter_id=chapter_id or None,
        due_at=_parse_due(due_at),
        status=status,
        items=validated,
        created_by=account.user_key if account else "teacher",
        source_filename=file.filename or "",
    )
    await session.commit()
    return {
        "id": assignment.id,
        "title": assignment.title,
        "item_count": len(validated),
        "total_score": assignment.total_score,
        "warnings": parsed["warnings"],
    }


@router.get("/assignments/{assignment_id}")
async def get_assignment(
    assignment_id: str,
    session: SessionDep,
    request: Request,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    teacher = _is_teacher(request)
    assignment, items = await _load_assignment(session, assignment_id)
    if not teacher and assignment.status == "draft":
        raise _fail(404, "ASSIGNMENT_NOT_FOUND", "作业不存在或未发布")
    payload = {
        "id": assignment.id,
        "title": assignment.title,
        "description": assignment.description,
        "chapter_id": assignment.chapter_id,
        "due_at": iso(assignment.due_at),
        "status": assignment.status,
        "total_score": assignment.total_score,
        "item_count": len(items),
        "items": [_item_payload(item, teacher) for item in items],
    }
    if teacher:
        subs = (
            await session.execute(select(Submission).where(Submission.assignment_id == assignment.id))
        ).scalars().all()
        graded = [sub for sub in subs if sub.status == "graded" and sub.source != "pending"]
        review = 0
        if subs:
            review = int(
                (
                    await session.execute(
                        select(func.count(SubmissionItem.id)).where(
                            SubmissionItem.submission_id.in_([sub.id for sub in subs]),
                            SubmissionItem.needs_review.is_(True),
                        )
                    )
                ).scalar_one()
            )
        payload["stats"] = {
            "submitted": len(subs),
            "graded": len(graded),
            "ungraded": len(subs) - len(graded),
            "needs_review": review,
            "avg_score": round(sum(sub.score for sub in graded) / len(graded)) if graded else None,
        }
    else:
        mine = (
            await session.execute(
                select(Submission).where(
                    Submission.assignment_id == assignment.id, Submission.user_key == user_key
                )
            )
        ).scalars().first()
        payload["my_submission"] = (await _submission_payload(session, mine)) if mine else None
    return payload


@router.patch("/assignments/{assignment_id}")
async def update_assignment(
    assignment_id: str,
    payload: AssignmentPatch,
    session: SessionDep,
    request: Request,
) -> dict:
    """修改作业元信息；草稿态或尚无提交时也支持更新题目与评分要点。"""
    _require_teacher_request(request)
    assignment, items = await _load_assignment(session, assignment_id)
    if payload.items is not None:
        sub_count = int(
            (
                await session.execute(
                    select(func.count(Submission.id)).where(Submission.assignment_id == assignment.id)
                )
            ).scalar_one()
        )
        if assignment.status != "draft" and sub_count > 0:
            raise _fail(400, "ASSIGNMENT_HAS_SUBMISSIONS", "已有学生提交，不能再修改作业题目")
        validated = _validate_items(payload.items)
        await session.execute(delete(AssignmentItem).where(AssignmentItem.assignment_id == assignment.id))
        new_items: list[AssignmentItem] = []
        for item in validated:
            row = AssignmentItem(
                id=new_id(),
                assignment_id=assignment.id,
                ordinal=item["ordinal"],
                type=item["type"],
                stem=item["stem"],
                reference=item["reference"],
                rubric=item["rubric"],
                score=item["score"],
                concept_id=item.get("concept_id"),
                difficulty=item.get("difficulty", "medium"),
            )
            session.add(row)
            new_items.append(row)
        items = new_items
        assignment.total_score = sum(item["score"] for item in validated)
    if payload.status is not None:
        if payload.status not in {"draft", "published", "closed"}:
            raise _fail(400, "INVALID_STATUS", "作业状态只能是 draft / published / closed")
        assignment.status = payload.status
    if payload.title is not None:
        assignment.title = payload.title.strip()
    if payload.description is not None:
        assignment.description = payload.description.strip()
    if payload.chapter_id is not None:
        assignment.chapter_id = payload.chapter_id or None
    if payload.due_at is not None:
        assignment.due_at = _parse_due(payload.due_at)
    await session.commit()
    return {
        "id": assignment.id,
        "title": assignment.title,
        "status": assignment.status,
        "chapter_id": assignment.chapter_id,
        "due_at": iso(assignment.due_at),
        "item_count": len(items),
        "total_score": assignment.total_score,
    }


@router.delete("/assignments/{assignment_id}", status_code=204)
async def delete_assignment(
    assignment_id: str,
    session: SessionDep,
    request: Request,
) -> None:
    _require_teacher_request(request)
    assignment, _ = await _load_assignment(session, assignment_id)
    submission_ids = (
        await session.execute(select(Submission.id).where(Submission.assignment_id == assignment.id))
    ).scalars().all()
    orphan_urls: set[str] = set()
    if submission_ids:
        sub_items = (
            await session.execute(
                select(SubmissionItem).where(SubmissionItem.submission_id.in_(submission_ids))
            )
        ).scalars().all()
        for row in sub_items:
            orphan_urls.update(_image_urls(row.image_paths))
        await session.execute(
            delete(SubmissionItem).where(SubmissionItem.submission_id.in_(submission_ids))
        )
        await session.execute(delete(Submission).where(Submission.id.in_(submission_ids)))
    await session.execute(delete(AssignmentItem).where(AssignmentItem.assignment_id == assignment.id))
    await session.execute(delete(Assignment).where(Assignment.id == assignment.id))
    await session.commit()
    # 清理不再被其他提交引用的作答上传图片，避免磁盘孤儿文件堆积
    if orphan_urls:
        remaining_raw = (await session.execute(select(SubmissionItem.image_paths))).scalars().all()
        still_used: set[str] = set()
        for raw in remaining_raw:
            still_used.update(_image_urls(raw))
        upload_root = UPLOAD_ROOT.resolve()
        for url in orphan_urls - still_used:
            candidate = (MEDIA_ROOT / url.removeprefix("/media/")).resolve()
            if upload_root in candidate.parents and candidate.is_file():
                try:
                    candidate.unlink()
                except OSError:
                    pass


@router.post("/assignments/{assignment_id}/submissions", status_code=201)
async def submit_assignment(
    assignment_id: str,
    payload: SubmissionCreate,
    session: SessionDep,
    request: Request,
    user_key: str | None = None,
    async_grade: bool = Query(default=False),
) -> dict:
    owner_key = ensure_owner(current_account(request), user_key)
    assignment, items = await _load_assignment(session, assignment_id)
    if assignment.status == "closed":
        raise _fail(400, "ASSIGNMENT_CLOSED", "作业已关闭，不能再提交")
    if assignment.status == "draft":
        raise _fail(400, "ASSIGNMENT_NOT_PUBLISHED", "作业还未发布")

    answers: dict[str, str] = {}
    images: dict[str, list[Path]] = {}
    for entry in payload.items:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("item_id") or "")
        if not item_id:
            continue
        answers[item_id] = str(entry.get("answer") or "")[:4000]
        paths: list[Path] = []
        for raw in (entry.get("image_paths") or [])[:MAX_IMAGES_PER_ITEM]:
            if not isinstance(raw, str) or not raw.startswith("/media/uploads/"):
                continue
            candidate = (MEDIA_ROOT / raw.removeprefix("/media/")).resolve()
            if MEDIA_ROOT.resolve() not in candidate.parents:
                continue
            if candidate.is_file() and candidate.suffix.lower() in {".jpg", ".png", ".webp"}:
                paths.append(candidate)
        if paths:
            images[item_id] = paths

    existing = (
        await session.execute(
            select(Submission).where(
                Submission.assignment_id == assignment.id, Submission.user_key == owner_key
            )
        )
    ).scalars().first()
    if existing and existing.source == "teacher":
        raise _fail(409, "TEACHER_GRADED", "教师已完成人工批改，不能再重新提交覆盖成绩")

    submission = existing or Submission(
        id=new_id(),
        assignment_id=assignment.id,
        course_id=assignment.course_id,
        user_key=owner_key,
    )
    submission.status = "grading"
    submission.submitted_at = utcnow()
    submission.error_code = None
    session.add(submission)
    await session.flush()

    if async_grade and (settings.llm_ready or settings.vision_ready):
        await session.commit()
        asyncio.create_task(_grade_submission_bg(submission.id, assignment.id, answers, images))
        return await _submission_payload(session, submission)

    results = await _grade_all(items, answers, images)
    await _persist_grade(session, submission, items, answers, images, results)
    await session.commit()
    return await _submission_payload(session, submission)


@router.get("/assignments/{assignment_id}/submissions")
async def list_submissions(
    assignment_id: str,
    session: SessionDep,
    request: Request,
) -> dict:
    _require_teacher_request(request)
    assignment, items = await _load_assignment(session, assignment_id)
    subs = (
        await session.execute(
            select(Submission)
            .where(Submission.assignment_id == assignment.id)
            .order_by(Submission.submitted_at.desc())
        )
    ).scalars().all()
    review_counts: dict[str, int] = {}
    if subs:
        for submission_id, count in (
            await session.execute(
                select(SubmissionItem.submission_id, func.count(SubmissionItem.id))
                .where(
                    SubmissionItem.submission_id.in_([sub.id for sub in subs]),
                    SubmissionItem.needs_review.is_(True),
                )
                .group_by(SubmissionItem.submission_id)
            )
        ).all():
            review_counts[submission_id] = int(count)
    all_users = (await session.execute(select(User).order_by(User.user_key))).scalars().all()
    user_names = {row.user_key: row.display_name for row in all_users}
    submitted_keys = {sub.user_key for sub in subs}
    missing_students = [
        {"user_key": row.user_key, "display_name": row.display_name}
        for row in all_users
        if row.role == "student" and row.user_key not in submitted_keys
    ]
    return {
        "assignment": {
            "id": assignment.id,
            "title": assignment.title,
            "total_score": assignment.total_score,
            "item_count": len(items),
        },
        "missing_students": missing_students,
        "items": [
            {
                "submission_id": sub.id,
                "user_key": sub.user_key,
                "display_name": user_names.get(sub.user_key, sub.user_key),
                "status": sub.status,
                "score": sub.score,
                "max_score": sub.max_score,
                "source": sub.source,
                "needs_review_count": review_counts.get(sub.id, 0),
                "submitted_at": iso(sub.submitted_at),
                "graded_at": iso(sub.graded_at),
            }
            for sub in subs
        ],
    }


@router.get("/submissions/{submission_id}")
async def get_submission(
    submission_id: str,
    session: SessionDep,
    request: Request,
    user_key: str = Depends(scoped_user_key),
) -> dict:
    submission = await session.get(Submission, submission_id)
    if submission is None:
        raise _fail(404, "SUBMISSION_NOT_FOUND", "提交不存在")
    if not _is_teacher(request) and submission.user_key != user_key:
        raise _fail(403, "FORBIDDEN", "只能查看自己的提交")
    return await _submission_payload(session, submission)


@router.patch("/submissions/{submission_id}/items/{item_id}")
async def patch_submission_item(
    submission_id: str,
    item_id: str,
    payload: SubmissionItemPatch,
    session: SessionDep,
    request: Request,
) -> dict:
    _require_teacher_request(request)
    submission = await session.get(Submission, submission_id)
    if submission is None:
        raise _fail(404, "SUBMISSION_NOT_FOUND", "提交不存在")
    item = await session.get(AssignmentItem, item_id)
    if item is None or item.assignment_id != submission.assignment_id:
        raise _fail(404, "ITEM_NOT_FOUND", "题目不属于该作业")
    row = (
        await session.execute(
            select(SubmissionItem).where(
                SubmissionItem.submission_id == submission.id, SubmissionItem.item_id == item_id
            )
        )
    ).scalars().first()
    if row is None:
        raise _fail(404, "NOT_SUBMITTED", "该题没有作答记录")

    if payload.score is not None:
        if payload.score > item.score:
            raise _fail(400, "SCORE_OUT_OF_RANGE", f"该题满分 {item.score} 分")
        row.score = payload.score
        row.needs_review = False
    if payload.feedback is not None:
        row.feedback = payload.feedback.strip()[:200]
    row.source = "teacher"
    row.verdict = "correct" if row.score >= item.score else ("wrong" if row.score <= 0 else "partial")

    rows = (
        await session.execute(select(SubmissionItem).where(SubmissionItem.submission_id == submission.id))
    ).scalars().all()
    submission.score = sum(entry.score for entry in rows)
    submission.max_score = sum(entry.max_score for entry in rows)
    submission.source = _summarize_source([entry.source for entry in rows])
    pending_count = sum(1 for entry in rows if entry.source == "pending")
    graded_max = sum(entry.max_score for entry in rows if entry.source != "pending")
    if _is_auto_overall_comment(submission.overall_comment):
        submission.overall_comment = _overall_comment(
            submission.score,
            submission.max_score,
            sum(1 for entry in rows if entry.needs_review),
            len(rows),
            pending_count=pending_count,
            graded_max_score=graded_max,
        )
    submission.graded_at = utcnow()
    await session.commit()
    return await _submission_payload(session, submission)


@router.patch("/submissions/{submission_id}")
async def patch_submission(
    submission_id: str,
    payload: SubmissionPatch,
    session: SessionDep,
    request: Request,
) -> dict:
    """教师修改整份提交的总评。"""
    _require_teacher_request(request)
    submission = await session.get(Submission, submission_id)
    if submission is None:
        raise _fail(404, "SUBMISSION_NOT_FOUND", "提交不存在")
    submission.overall_comment = payload.overall_comment.strip()[:300]
    submission.graded_at = utcnow()
    await session.commit()
    return await _submission_payload(session, submission)


@router.post("/submissions/{submission_id}/regrade")
async def regrade_submission(
    submission_id: str,
    session: SessionDep,
    request: Request,
    async_grade: bool = Query(default=False),
) -> dict:
    _require_teacher_request(request)
    submission = await session.get(Submission, submission_id)
    if submission is None:
        raise _fail(404, "SUBMISSION_NOT_FOUND", "提交不存在")
    _, items = await _load_assignment(session, submission.assignment_id)
    rows = (
        await session.execute(select(SubmissionItem).where(SubmissionItem.submission_id == submission.id))
    ).scalars().all()
    answers = {row.item_id: row.answer_text for row in rows}
    images: dict[str, list[Path]] = {}
    for row in rows:
        for url in _image_urls(row.image_paths):
            path = MEDIA_ROOT / url.removeprefix("/media/")
            if path.is_file():
                images.setdefault(row.item_id, []).append(path)

    if async_grade and (settings.llm_ready or settings.vision_ready):
        submission.status = "grading"
        submission.error_code = None
        await session.commit()
        asyncio.create_task(_grade_submission_bg(submission.id, submission.assignment_id, answers, images))
        return await _submission_payload(session, submission)

    results = await _grade_all(items, answers, images)
    await _persist_grade(session, submission, items, answers, images, results)
    await session.commit()
    return await _submission_payload(session, submission)


from app.db import SessionFactory as AsyncSessionLocal  # noqa: E402