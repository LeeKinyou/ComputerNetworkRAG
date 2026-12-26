"""初始化种子契约：外键开启时仍能按依赖顺序灌入完整演示数据，且可重复执行。"""

from __future__ import annotations

import app.db  # noqa: F401  先完成 db → seed 的初始化顺序
from sqlalchemy import func, select

from app.models import Chapter, Chunk, Concept, ConceptEdge, Course, Document, Question
from app.seed import COURSE_ID, CONCEPTS, CHAPTERS, EDGES, QUESTIONS, SEED_DOCUMENTS, seed_if_empty
from _support import memory_db


async def test_seed_if_empty_builds_dataset_with_foreign_keys(monkeypatch):
    async with memory_db(foreign_keys=True) as factory:
        monkeypatch.setattr("app.seed.SessionFactory", factory)
        await seed_if_empty()

        async with factory() as session:
            assert await session.scalar(select(func.count(Course.id))) == 1
            assert await session.scalar(select(func.count(Chapter.id))) == len(CHAPTERS)
            assert await session.scalar(select(func.count(Concept.id))) == len(CONCEPTS)
            assert await session.scalar(select(func.count(ConceptEdge.id))) == len(EDGES)
            assert await session.scalar(select(func.count(Document.id))) == len(SEED_DOCUMENTS)
            expected_chunks = sum(len(item["chunks"]) for item in SEED_DOCUMENTS)
            assert await session.scalar(select(func.count(Chunk.id))) == expected_chunks
            assert await session.scalar(select(func.count(Question.id))) == len(QUESTIONS)

            course = await session.get(Course, COURSE_ID)
            assert course is not None


async def test_seed_if_empty_is_idempotent(monkeypatch):
    async with memory_db(foreign_keys=True) as factory:
        monkeypatch.setattr("app.seed.SessionFactory", factory)
        await seed_if_empty()

        async with factory() as session:
            first = (
                await session.scalar(select(func.count(Document.id))),
                await session.scalar(select(func.count(Chunk.id))),
                await session.scalar(select(func.count(Question.id))),
            )

        await seed_if_empty()

        async with factory() as session:
            second = (
                await session.scalar(select(func.count(Document.id))),
                await session.scalar(select(func.count(Chunk.id))),
                await session.scalar(select(func.count(Question.id))),
            )
        assert second == first


async def test_seed_users_syncs_auth_accounts_and_skips_demo_in_prod(monkeypatch):
    from app.config import settings
    from app.models import User

    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(
        settings,
        "auth_accounts",
        "prof_wang:teacher:secret1;stu_chen:student:secret2",
    )

    async with memory_db(foreign_keys=True) as factory:
        monkeypatch.setattr("app.seed.SessionFactory", factory)
        await seed_if_empty()

        async with factory() as session:
            keys = set((await session.execute(select(User.user_key))).scalars().all())
            assert "prof_wang" in keys
            assert "stu_chen" in keys
            assert "stu_lin" not in keys
            assert "stu_zhao" not in keys


def test_seed_questions_match_their_concept_chapters():
    concept_chapter = {cid: chapter_id for cid, chapter_id, _, _ in CONCEPTS}
    for q in QUESTIONS:
        cid = q.get("concept_id")
        if cid and cid in concept_chapter:
            assert q["chapter_id"] == concept_chapter[cid], (
                f"题目 {q['id']} 挂载章节 {q['chapter_id']} 与知识点 {cid} 所属章节 {concept_chapter[cid]} 不一致"
            )


