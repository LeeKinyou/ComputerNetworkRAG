"""文档 → 知识图谱链路：上传自动抽取、图谱合并、详情出处、重抽幂等与删除清理。"""

from __future__ import annotations

import json

import pytest
from _support import api_harness, seed_course
from sqlalchemy import select

import app.db  # noqa: F401  先完成 db → seed 的初始化顺序
from app import doc_graph
from app.config import settings
from app.models import DocumentConcept, DocumentConceptEdge
from app.retrieval import Retriever
from app.seed import COURSE_ID

FIRST_PAYLOAD = {
    "title": "计算机科学与技术专业培养方案",
    "concepts": [
        {"name": "操作系统", "node_kind": "concept", "group": "课程体系", "description": "专业核心课，学习资源管理原理与方法。"},
        {"name": "计算机网络B", "node_kind": "concept", "group": "课程体系", "description": "专业核心课，学习网络体系结构与协议机制。"},
        {"name": "培养目标", "node_kind": "topic", "group": "培养目标", "description": "培养高素质创新型工程人才。"},
        {"name": "操作系统", "node_kind": "concept", "group": "课程体系", "description": "重复节点应被去重。"},
    ],
    "relations": [
        {"source": "培养目标", "target": "操作系统", "kind": "contains"},
        {"source": "操作系统", "target": "计算机网络B", "kind": "related"},
        {"source": "培养目标", "target": "不存在的节点", "kind": "contains"},
    ],
}


@pytest.fixture
def fresh_retriever(monkeypatch):
    retriever = Retriever()
    monkeypatch.setattr("app.api.retriever", retriever)
    return retriever


@pytest.fixture
def llm_stub(monkeypatch):
    state = {"payload": FIRST_PAYLOAD, "calls": []}

    async def fake_call(prompt: str) -> str:
        state["calls"].append(prompt)
        payload = state["payload"]
        if isinstance(payload, Exception):
            raise payload
        return json.dumps(payload, ensure_ascii=False)

    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(doc_graph, "_call_llm", fake_call)
    return state


def test_normalize_extraction_dedupes_clamps_and_filters_relations():
    payload = {
        "title": " 培养方案 ",
        "concepts": [
            {"name": " 操作系统 ", "node_kind": "CONCEPT", "group": " 课程体系 ", "description": " 管理资源 "},
            {"name": "操作系统", "node_kind": "concept", "group": "课程体系", "description": "重复"},
            {"name": "计算机网络B", "node_kind": "weird", "group": "课程体系", "description": "x" * 300},
            {"name": "毕业要求", "node_kind": "topic", "description": "未给 group 时归入默认分组。"},
            {"name": "", "description": "忽略"},
            "not-a-dict",
        ],
        "relations": [
            {"source": "操作系统", "target": "计算机网络B", "kind": "prerequisite"},
            {"source": "操作系统", "target": "计算机网络B", "kind": "prerequisite"},
            {"source": "操作系统", "target": "不存在", "kind": "contains"},
            {"source": "操作系统", "target": "操作系统", "kind": "related"},
            {"source": "计算机网络B", "target": "操作系统", "kind": "weird"},
            "bad-relation",
        ],
    }
    topic, concepts, relations = doc_graph.normalize_extraction(payload)
    assert topic == "培养方案"
    assert [concept["name"] for concept in concepts] == ["操作系统", "计算机网络B", "毕业要求"]
    assert [concept["node_kind"] for concept in concepts] == ["concept", "concept", "topic"]
    assert [concept["group"] for concept in concepts] == ["课程体系", "课程体系", "核心知识点"]
    assert len(concepts[1]["description"]) == doc_graph.MAX_DESC_CHARS
    assert relations == [
        {"source_key": "操作系统", "target_key": "计算机网络b", "kind": "prerequisite"},
        {"source_key": "计算机网络b", "target_key": "操作系统", "kind": "related"},
    ]


def test_build_batches_keeps_short_doc_in_one_batch_and_caps_long_doc():
    chunks = [(1, "a" * 100), (2, "b" * 100)]
    batches = doc_graph.build_batches(chunks)
    assert len(batches) == 1
    assert "[第1页]" in batches[0] and "[第2页]" in batches[0]

    long_chunks = [(i, "x" * 5000) for i in range(1, 21)]
    long_batches = doc_graph.build_batches(long_chunks)
    assert 1 < len(long_batches) <= doc_graph.MAX_BATCHES
    assert all(len(batch) <= doc_graph.BATCH_CHARS + 200 for batch in long_batches)


async def test_upload_extracts_graph_and_merges_into_graph_endpoint(llm_stub, fresh_retriever):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        content = (
            "# 培养目标\n\n培养高素质创新型工程人才。\n\n"
            "# 专业核心课\n\n操作系统与计算机网络B是专业核心课。\n"
        ).encode()
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("培养方案.md", content, "text/markdown")},
            data={"title": "培养方案"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "ready"
        assert body["graph"]["status"] == "ready"
        assert body["graph"]["nodes"] == 3
        assert body["graph"]["relations"] == 2
        assert body["graph"]["topic"] == "计算机科学与技术专业培养方案"
        doc_id = body["id"]

        graph = (await client.get(f"/api/v2/courses/{COURSE_ID}/graph")).json()
        # 4 个预置概念 + 3 个文档抽取节点；1 条预置边 + 2 条抽取边
        assert len(graph["nodes"]) == 7
        assert len(graph["links"]) == 3
        assert [chapter["title"] for chapter in graph["chapters"]] == [
            "数据链路层",
            "网络层",
            "课程体系",
            "培养目标",
        ]
        assert [chapter.get("kind") for chapter in graph["chapters"]] == [
            "chapter",
            "chapter",
            "document",
            "document",
        ]
        doc_nodes = [node for node in graph["nodes"] if node.get("source") == "document"]
        assert [node["name"] for node in doc_nodes] == ["操作系统", "计算机网络B", "培养目标"]
        by_name = {node["name"]: node for node in doc_nodes}
        assert [node["node_kind"] for node in doc_nodes] == ["concept", "concept", "topic"]
        assert all(node["question_count"] == 0 for node in doc_nodes)
        seed_nodes = [node for node in graph["nodes"] if node.get("source") != "document"]
        assert all(node["node_kind"] == "concept" for node in seed_nodes)
        assert all(isinstance(node["question_count"], int) for node in seed_nodes)
        # 同一文档的不同语义分组拿到不同 category（不同颜色），不再整份文档一个颜色
        assert by_name["操作系统"]["category"] == by_name["计算机网络B"]["category"] == 2
        assert by_name["培养目标"]["category"] == 3
        assert len({node["chapter_id"] for node in doc_nodes}) == 2
        chapter_by_id = {chapter["id"]: chapter for chapter in graph["chapters"]}
        for node in doc_nodes:
            chapter = chapter_by_id[node["chapter_id"]]
            assert chapter["document_id"] == doc_id
            assert chapter["document_topic"] == "计算机科学与技术专业培养方案"
            assert chapter["group"] == node["group"]

        listing = (await client.get(f"/api/v2/courses/{COURSE_ID}/documents")).json()
        uploaded = next(item for item in listing["items"] if item["id"] == doc_id)
        assert uploaded["graph_node_count"] == 3
        assert uploaded["graph_topic"] == "计算机科学与技术专业培养方案"

        # 详情能按知识点名在所属文档分块里定位原文
        os_node = next(node for node in doc_nodes if node["name"] == "操作系统")
        detail = (await client.get(f"/api/v2/concepts/{os_node['id']}")).json()
        assert detail["title"] == "操作系统"
        assert detail["description"].startswith("专业核心课")
        assert detail["chapter_id"] == os_node["chapter_id"]
        assert detail["group"] == "课程体系"
        assert detail["node_kind"] == "concept"
        assert detail["question_count"] == 0
        assert detail["sources"], "应能定位到包含该知识点的文档分块"
        assert detail["sources"][0]["title"] == "计算机科学与技术专业培养方案"
        assert detail["sources"][0]["document_id"] == doc_id
        assert detail["sources"][0]["chunk_id"]
        assert detail["sources"][0]["locator"]["page"] is None

        async with factory() as session:
            rows = (await session.execute(select(DocumentConcept))).scalars().all()
            edges = (await session.execute(select(DocumentConceptEdge))).scalars().all()
            assert len(rows) == 3 and len(edges) == 2
            assert all(row.chunk_id for row in rows)
            assert {row.name: row.node_kind for row in rows} == {
                "操作系统": "concept",
                "计算机网络B": "concept",
                "培养目标": "topic",
            }
            os_row = next(row for row in rows if row.name == "操作系统")
            os_detail_edges = [
                edge for edge in edges if os_row.id in (edge.source_id, edge.target_id)
            ]
            assert len(os_detail_edges) == 2


async def test_reextract_replaces_old_graph_idempotently(llm_stub, fresh_retriever):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("方案.md", "# 核心课\n\n操作系统原理。".encode(), "text/markdown")},
        )
        doc_id = response.json()["id"]
        assert response.json()["graph"]["nodes"] == 3

        llm_stub["payload"] = {
            "title": "新版培养方案",
            "concepts": [{"name": "毕业要求", "node_kind": "topic", "group": "培养目标", "description": "11 项毕业要求。"}],
            "relations": [],
        }
        again = await client.post(f"/api/v2/documents/{doc_id}/graph")
        assert again.status_code == 200
        assert again.json() == {
            "status": "ready",
            "nodes": 1,
            "relations": 0,
            "topic": "新版培养方案",
        }

        async with factory() as session:
            rows = (await session.execute(select(DocumentConcept))).scalars().all()
            edges = (await session.execute(select(DocumentConceptEdge))).scalars().all()
            assert [row.name for row in rows] == ["毕业要求"]
            assert rows[0].node_kind == "topic"
            assert edges == []

        graph = (await client.get(f"/api/v2/courses/{COURSE_ID}/graph")).json()
        assert len(graph["nodes"]) == 5  # 4 预置 + 1 重抽
        last_node = next(node for node in graph["nodes"] if node["name"] == "毕业要求")
        assert last_node["node_kind"] == "topic"
        assert last_node["question_count"] == 0
        last_chapter = graph["chapters"][-1]
        assert last_chapter["title"] == "培养目标"
        assert last_chapter["document_topic"] == "新版培养方案"
        assert last_chapter["kind"] == "document"


async def test_delete_document_removes_its_graph(llm_stub, fresh_retriever):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("方案.md", "# 核心课\n\n操作系统原理。".encode(), "text/markdown")},
        )
        doc_id = response.json()["id"]
        deleted = await client.delete(f"/api/v2/documents/{doc_id}")
        assert deleted.status_code == 204

        async with factory() as session:
            assert (await session.execute(select(DocumentConcept))).scalars().all() == []
            assert (await session.execute(select(DocumentConceptEdge))).scalars().all() == []

        graph = (await client.get(f"/api/v2/courses/{COURSE_ID}/graph")).json()
        assert len(graph["nodes"]) == 4
        assert len(graph["chapters"]) == 2


async def test_llm_failure_keeps_upload_and_marks_graph_failed(llm_stub, fresh_retriever):
    llm_stub["payload"] = RuntimeError("llm timeout")
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("方案.md", "# 核心课\n\n操作系统原理。".encode(), "text/markdown")},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "ready"
        assert body["chunk_count"] == 1
        assert body["graph"]["status"] == "failed"
        assert body["graph"]["nodes"] == 0

        graph = (await client.get(f"/api/v2/courses/{COURSE_ID}/graph")).json()
        assert len(graph["nodes"]) == 4  # 只有预置节点，上传链路没被拖垮


async def test_upload_without_llm_marks_graph_unavailable(monkeypatch, fresh_retriever):
    monkeypatch.setattr(settings, "llm_api_key", "")
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("方案.md", "# 核心课\n\n操作系统原理。".encode(), "text/markdown")},
        )
        assert response.status_code == 201
        assert response.json()["graph"]["status"] == "unavailable"
        assert response.json()["graph"]["nodes"] == 0


async def test_rebuild_graph_missing_document_returns_404(fresh_retriever):
    async with api_harness() as (client, _factory):
        response = await client.post("/api/v2/documents/does-not-exist/graph")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_upload_async_graph_returns_immediately_and_patch_chapter(monkeypatch, llm_stub, fresh_retriever):
    scheduled: list[str] = []

    async def fake_bg(doc_id: str) -> None:
        scheduled.append(doc_id)

    monkeypatch.setattr("app.api.run_document_graph_task", fake_bg)
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.post(
            f"/api/v2/courses/{COURSE_ID}/documents",
            files={"file": ("async.md", "# 标题\n\n操作系统原理。".encode(), "text/markdown")},
            data={"title": "异步讲义", "chapter_id": "ch1", "async_graph": "true"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["chapter_id"] == "ch1"
        assert body["graph"]["status"] == "extracting"
        assert scheduled == [body["id"]]

        patched = await client.patch(
            f"/api/v2/documents/{body['id']}",
            json={"chapter_id": "ch2"},
        )
        assert patched.status_code == 200
        assert patched.json()["chapter_id"] == "ch2"