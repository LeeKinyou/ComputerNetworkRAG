"""鉴权契约：登录、角色隔离、越权拦截与退出。

默认测试环境关闭鉴权（见 conftest.py），这里显式打开并还原，
用 httpx 的 cookie jar 模拟真实浏览器会话。
"""

from __future__ import annotations

import pytest

from app.config import settings
from _support import api_harness, seed_course

ACCOUNTS = (
    "teacher:teacher:teach-pass;"
    "demo_user:student:demo-pass;"
    "stu_lin:student:lin-pass"
)


@pytest.fixture
def auth_on():
    original = settings.auth_enabled
    original_accounts = settings.auth_accounts
    settings.auth_enabled = True
    settings.auth_accounts = ACCOUNTS
    try:
        yield
    finally:
        settings.auth_enabled = original
        settings.auth_accounts = original_accounts


async def login(client, username: str, password: str):
    return await client.post("/api/v2/auth/login", json={"username": username, "password": password})


async def test_anonymous_is_rejected(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await client.get("/api/v2/learning/next", params={"user_key": "demo_user"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "UNAUTHORIZED"

        # 健康检查与登录接口保持开放
        assert (await client.get("/api/v2/health")).status_code == 200
        me = await client.get("/api/v2/auth/me")
        assert me.status_code == 200
        assert me.json()["authenticated"] is False


async def test_bad_password_is_rejected(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        response = await login(client, "demo_user", "wrong")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_student_sees_only_self(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        assert (await login(client, "stu_lin", "lin-pass")).status_code == 200

        me = (await client.get("/api/v2/auth/me")).json()
        assert me["user"]["username"] == "stu_lin"
        assert me["user"]["role"] == "student"
        assert me["user"]["user_key"] == "stu_lin"
        # 库里没有账号资料时，展示名回退到 user_key
        assert me["user"]["display_name"] == "stu_lin"

        # 不传 user_key：按当前身份落到 stu_lin
        own = await client.get("/api/v2/learning/next")
        assert own.status_code == 200
        assert own.json()["user_key"] == "stu_lin"

        # 显式要看 demo_user：拦下
        other = await client.get("/api/v2/learning/next", params={"user_key": "demo_user"})
        assert other.status_code == 403
        assert other.json()["error"]["code"] == "FORBIDDEN"


async def test_student_cannot_write_as_someone_else(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        await login(client, "stu_lin", "lin-pass")

        payload = {"course_id": "course_cn", "title": "冒名会话", "user_key": "demo_user"}
        response = await client.post("/api/v2/chat-sessions", json=payload)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"

        # 不带 user_key 时绑定到自己
        ok = await client.post("/api/v2/chat-sessions", json={"course_id": "course_cn", "title": "自己的会话"})
        assert ok.status_code == 201


async def test_teacher_can_switch_students(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        assert (await login(client, "teacher", "teach-pass")).status_code == 200

        me = (await client.get("/api/v2/auth/me")).json()
        assert me["user"]["role"] == "teacher"

        for key in ("demo_user", "stu_lin"):
            response = await client.get("/api/v2/learning/next", params={"user_key": key})
            assert response.status_code == 200
            assert response.json()["user_key"] == key


async def test_teacher_only_endpoint_rejects_student(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        await login(client, "stu_lin", "lin-pass")
        assert (await client.get("/api/v2/analytics/students")).status_code == 403

        await client.post("/api/v2/auth/logout")
        await login(client, "teacher", "teach-pass")
        assert (await client.get("/api/v2/analytics/students")).status_code == 200


async def test_document_write_endpoints_require_teacher(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)

        # 教师可上传文档
        await login(client, "teacher", "teach-pass")
        uploaded = await client.post(
            "/api/v2/courses/course_cn/documents",
            files={"file": ("lecture.md", "# 讲义\n\n子网掩码。".encode(), "text/markdown")},
            data={"title": "教师讲义"},
        )
        assert uploaded.status_code == 201
        doc_id = uploaded.json()["id"]

        # 学生不可上传、重抽图谱或删除文档
        await client.post("/api/v2/auth/logout")
        await login(client, "stu_lin", "lin-pass")
        assert (
            await client.post(
                "/api/v2/courses/course_cn/documents",
                files={"file": ("stu.md", "# 学生\n\n内容。".encode(), "text/markdown")},
            )
        ).status_code == 403
        assert (await client.post(f"/api/v2/documents/{doc_id}/graph")).status_code == 403
        assert (await client.delete(f"/api/v2/documents/{doc_id}")).status_code == 403

        # 教师可重抽图谱与删除
        await client.post("/api/v2/auth/logout")
        await login(client, "teacher", "teach-pass")
        assert (await client.post(f"/api/v2/documents/{doc_id}/graph")).status_code == 200
        assert (await client.delete(f"/api/v2/documents/{doc_id}")).status_code == 204


async def test_logout_invalidates_session(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        await login(client, "demo_user", "demo-pass")
        assert (await client.get("/api/v2/learning/next")).status_code == 200

        assert (await client.post("/api/v2/auth/logout")).status_code == 200
        assert (await client.get("/api/v2/learning/next")).status_code == 401


async def test_beta_mode_controls_demo_accounts_visibility(auth_on, monkeypatch):
    async with api_harness() as (client, factory):
        await seed_course(factory)

        monkeypatch.setattr(settings, "app_env", "prod")
        prod_me = (await client.get("/api/v2/auth/me")).json()
        assert prod_me["beta_mode"] is False
        assert prod_me["demo_accounts"] == []

        monkeypatch.setattr(settings, "app_env", "beta")
        beta_me = (await client.get("/api/v2/auth/me")).json()
        assert beta_me["beta_mode"] is True
        usernames = {item["username"] for item in beta_me["demo_accounts"]}
        assert {"teacher", "demo_user", "stu_lin"} <= usernames


async def test_teacher_cannot_write_into_student_records_but_can_dry_run(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        await login(client, "teacher", "teach-pass")

        # 教师不可借壳替学生写入会话、笔记、作答或计划偏好
        assert (
            await client.post(
                "/api/v2/chat-sessions",
                json={"course_id": "course_cn", "title": "替学生建", "user_key": "stu_lin"},
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v2/practice/attempts",
                json={"question_id": "q_arp", "answer": "B", "user_key": "stu_lin"},
            )
        ).status_code == 403
        assert (
            await client.put(
                "/api/v2/learning/preferences",
                json={"daily_minutes": 60, "user_key": "stu_lin"},
            )
        ).status_code == 403

        # 教师使用 dry_run 演示做题不落库、不污染学生统计
        preview = await client.post(
            "/api/v2/practice/attempts",
            json={"question_id": "q_arp", "answer": "B", "dry_run": True},
        )
        assert preview.status_code == 201
        assert preview.json()["dry_run"] is True
        assert preview.json()["correct"] is True
        stats = (await client.get("/api/v2/practice/stats", params={"user_key": "stu_lin"})).json()
        assert stats["total"] == 0


async def test_document_citations_isolate_student_questions(auth_on):
    from app.models import ChatSession, Document, Run
    from app.seed import COURSE_ID

    async with api_harness() as (client, factory):
        await seed_course(factory)
        async with factory() as session:
            session.add(
                Document(
                    id="doc_priv",
                    course_id=COURSE_ID,
                    title="测试讲义",
                    filename="priv.md",
                    mime="text/markdown",
                    size=10,
                    status="ready",
                    chunk_count=1,
                )
            )
            session.add_all(
                [
                    ChatSession(id="s_demo", course_id=COURSE_ID, title="demo", user_key="demo_user"),
                    ChatSession(id="s_lin", course_id=COURSE_ID, title="lin", user_key="stu_lin"),
                ]
            )
            session.add_all(
                [
                    Run(
                        id="r_demo",
                        session_id="s_demo",
                        course_id=COURSE_ID,
                        user_key="demo_user",
                        question="demo 的私密提问",
                        mode="agent",
                        status="completed",
                        citations=[{"document_id": "doc_priv", "chunk_id": "ck1", "score": 0.9}],
                    ),
                    Run(
                        id="r_lin",
                        session_id="s_lin",
                        course_id=COURSE_ID,
                        user_key="stu_lin",
                        question="林晓的提问",
                        mode="agent",
                        status="completed",
                        citations=[{"document_id": "doc_priv", "chunk_id": "ck1", "score": 0.8}],
                    ),
                    Run(
                        id="r_wait",
                        session_id="s_lin",
                        course_id=COURSE_ID,
                        user_key="stu_lin",
                        question="重建索引",
                        mode="agent",
                        status="waiting_user",
                        pending_input={"input_id": "apv_1", "kind": "approval"},
                    ),
                ]
            )
            await session.commit()

        await login(client, "stu_lin", "lin-pass")
        student_view = (await client.get("/api/v2/documents/doc_priv/citations")).json()
        assert [item["question"] for item in student_view["items"]] == ["林晓的提问"]

        # 学生不得审批课程写操作
        approve_attempt = await client.post(
            "/api/v2/runs/r_wait/inputs",
            json={"input_id": "apv_1", "approved": True},
        )
        assert approve_attempt.status_code == 403

        await client.post("/api/v2/auth/logout")
        await login(client, "teacher", "teach-pass")
        teacher_view = (await client.get("/api/v2/documents/doc_priv/citations")).json()
        assert {item["question"] for item in teacher_view["items"]} == {"demo 的私密提问", "林晓的提问"}


async def test_media_uploads_requires_auth_when_enabled(auth_on):
    async with api_harness() as (client, factory):
        await seed_course(factory)
        res = await client.get("/media/uploads/does-not-exist.png")
        assert res.status_code == 401

