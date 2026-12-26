"""第三批后端契约：计划偏好持久化、概念跳过/聚焦、题目查看解析、子网计算训练与错因诊断、作业回流画像。"""

from __future__ import annotations

from _support import api_harness, seed_course

from app.config import settings
from app.models import Assignment, AssignmentItem, Submission, SubmissionItem
from app.seed import COURSE_ID


async def test_plan_preferences_skip_focus_and_budget():
    async with api_harness() as (client, factory):
        await seed_course(factory)

        # 默认偏好
        default_pref = (await client.get("/api/v2/learning/preferences", params={"user_key": "demo_user"})).json()
        assert default_pref["daily_minutes"] == 45
        assert default_pref["focus_chapter_id"] is None
        assert default_pref["skipped_concepts"] == []

        # 设每日预算 15 分钟 + 聚焦第 2 章 + 暂缓 c_arp
        saved = await client.put(
            "/api/v2/learning/preferences",
            json={
                "daily_minutes": 15,
                "focus_chapter_id": "ch2",
                "skipped_concepts": ["c_arp"],
                "user_key": "demo_user",
            },
        )
        assert saved.status_code == 200
        assert saved.json()["daily_minutes"] == 15
        assert saved.json()["focus_chapter_id"] == "ch2"
        assert saved.json()["skipped_concepts"] == ["c_arp"]

        plan = (await client.get("/api/v2/learning/next", params={"user_key": "demo_user", "limit": 4})).json()
        assert plan["preferences"]["focus_chapter_id"] == "ch2"
        assert all(task["concept_id"] != "c_arp" for task in plan["tasks"])
        # 聚焦 ch2，首任务应是 ch2 剩余概念 c_tcp，且时长预算 15 分钟把本周压成 1 条
        assert plan["tasks"][0]["concept_id"] == "c_tcp"
        assert len(plan["tasks"]) == 1

        # 暂缓先修概念 c_mac 后，即使后继 c_arp 仍未掌握，c_mac 也不应原地复活
        await client.put(
            "/api/v2/learning/preferences",
            json={
                "daily_minutes": 90,
                "focus_chapter_id": None,
                "skipped_concepts": ["c_mac"],
                "user_key": "demo_user",
            },
        )
        plan90 = (await client.get("/api/v2/learning/next", params={"user_key": "demo_user"})).json()
        all_ids = [t["concept_id"] for t in plan90["tasks"]] + [
            t["concept_id"] for t in plan90["stages"][1]["tasks"]
        ]
        assert "c_mac" not in all_ids
        assert len(plan90["tasks"]) >= 3


async def test_question_reveal_returns_explanation_without_creating_attempt():
    async with api_harness() as (client, factory):
        await seed_course(factory)

        revealed = await client.get("/api/v2/questions/q_arp/reveal")
        assert revealed.status_code == 200
        body = revealed.json()
        assert body["expected"] == "B"
        assert "ARP" in body["explanation"]

        # 未写入作答记录，不污染统计
        stats = (await client.get("/api/v2/practice/stats", params={"user_key": "demo_user"})).json()
        assert stats["total"] == 0


async def test_subnet_drill_check_diagnoses_errors_and_feeds_analytics():
    async with api_harness() as (client, factory):
        await seed_course(factory)

        drills = (await client.get("/api/v2/practice/subnet-drill", params={"count": 3})).json()
        assert len(drills["items"]) == 3
        assert "network_address" not in drills["items"][0]

        # 1) 全对
        ok = (
            await client.post(
                "/api/v2/practice/subnet-drill/check",
                json={
                    "ip": "192.168.10.137",
                    "prefix": 27,
                    "network_address": "192.168.10.128",
                    "broadcast_address": "192.168.10.159",
                    "usable_host_count": 30,
                    "user_key": "demo_user",
                },
            )
        ).json()
        assert ok["correct"] is True
        assert ok["error_type"] == ""

        # 2) 可用主机忘减 2
        forgot_minus_2 = (
            await client.post(
                "/api/v2/practice/subnet-drill/check",
                json={
                    "ip": "192.168.10.137",
                    "prefix": 27,
                    "network_address": "192.168.10.128",
                    "broadcast_address": "192.168.10.159",
                    "usable_host_count": 32,
                    "user_key": "demo_user",
                },
            )
        ).json()
        assert forgot_minus_2["correct"] is False
        assert forgot_minus_2["error_type"] == "usable_formula"
        assert forgot_minus_2["fields"] == {"network": True, "broadcast": True, "usable": False}

        # 3) 块对齐错误
        bad_align = (
            await client.post(
                "/api/v2/practice/subnet-drill/check",
                json={
                    "ip": "192.168.10.137",
                    "prefix": 27,
                    "network_address": "192.168.10.0",
                    "broadcast_address": "192.168.10.159",
                    "usable_host_count": 30,
                    "user_key": "demo_user",
                },
            )
        ).json()
        assert bad_align["error_type"] == "block_alignment"

        err_stats = (await client.get("/api/v2/analytics/error-types")).json()
        assert err_stats["total_drills"] == 3
        assert err_stats["wrong_drills"] == 2
        by_key = {item["key"]: item for item in err_stats["items"]}
        assert by_key["usable_formula"]["count"] == 1
        assert by_key["block_alignment"]["count"] == 1
        assert by_key["usable_formula"]["pct"] == 50


async def test_graded_assignment_feeds_profile_and_stats(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "")
    async with api_harness() as (client, factory):
        await seed_course(factory)
        async with factory() as session:
            session.add(
                Assignment(
                    id="asg_p3",
                    course_id=COURSE_ID,
                    chapter_id="ch2",
                    title="TCP 作业",
                    total_score=10,
                    status="published",
                )
            )
            session.add(
                AssignmentItem(
                    id="ai_p3",
                    assignment_id="asg_p3",
                    ordinal=1,
                    type="short",
                    stem="解释 TCP",
                    score=10,
                    concept_id="c_tcp",
                )
            )
            session.add(
                Submission(
                    id="sub_p3",
                    assignment_id="asg_p3",
                    course_id=COURSE_ID,
                    user_key="demo_user",
                    status="graded",
                    score=9,
                    max_score=10,
                    source="llm",
                )
            )
            session.add(
                SubmissionItem(
                    id="si_p3",
                    submission_id="sub_p3",
                    item_id="ai_p3",
                    answer_text="面向连接可靠传输",
                    score=9,
                    max_score=10,
                    verdict="correct",
                    source="llm",
                )
            )
            await session.commit()

        stats = (await client.get("/api/v2/practice/stats", params={"user_key": "demo_user"})).json()
        assert stats["assignment_summary"] == {
            "submitted": 1,
            "graded": 1,
            "pending": 0,
            "total_score": 9,
            "total_max": 10,
            "avg_rate": 90,
        }

        # build_profile 已并入作业高分证据：c_tcp 在 /learning/next 和 /analytics/concepts 保持一致
        plan = (await client.get("/api/v2/learning/next", params={"user_key": "demo_user"})).json()
        assert plan["summary"]["mastered"] == 1
        concepts = (await client.get("/api/v2/analytics/concepts", params={"user_key": "demo_user"})).json()
        tcp_row = next(item for item in concepts["items"] if item["concept_id"] == "c_tcp")
        assert tcp_row["state"] == "mastered"
        assert tcp_row["attempts"] == 1

        # 无截止日期的已发布未交作业也会出现在学习计划中
        async with factory() as session:
            session.add(
                Assignment(
                    id="asg_nodue",
                    course_id=COURSE_ID,
                    chapter_id="ch2",
                    title="不限截止作业",
                    total_score=10,
                    due_at=None,
                    status="published",
                )
            )
            await session.commit()
        plan2 = (await client.get("/api/v2/learning/next", params={"user_key": "demo_user"})).json()
        assert any(task.get("assignment_id") == "asg_nodue" for task in plan2["tasks"])

        # learning/trend?days=30 时 last_week 始终是严格 7 天而非 23 天
        trend30 = (await client.get("/api/v2/learning/trend", params={"user_key": "demo_user", "days": 30})).json()
        assert len(trend30["items"]) == 30
        assert trend30["last_week"]["days"] <= 7


async def test_wrongbook_returns_options_explanation_and_solved_items():
    from datetime import timedelta
    from app.models import Attempt, SubnetDrillAttempt, User
    from app.util import utcnow

    async with api_harness() as (client, factory):
        await seed_course(factory)
        now = utcnow()
        async with factory() as session:
            session.add_all(
                [
                    User(user_key="teacher", display_name="教师", role="teacher", note=""),
                    User(user_key="stu_drill", display_name="仅子网学生", role="student", note=""),
                    Attempt(
                        id="w1",
                        course_id=COURSE_ID,
                        question_id="q_arp",
                        user_key="demo_user",
                        chapter_id="ch2",
                        answer="A",
                        is_correct=False,
                        created_at=now - timedelta(hours=3),
                    ),
                    Attempt(
                        id="w2",
                        course_id=COURSE_ID,
                        question_id="q_tcp",
                        user_key="demo_user",
                        chapter_id="ch2",
                        answer="B",
                        is_correct=False,
                        created_at=now - timedelta(hours=2),
                    ),
                    Attempt(
                        id="w3",
                        course_id=COURSE_ID,
                        question_id="q_tcp",
                        user_key="demo_user",
                        chapter_id="ch2",
                        answer="A",
                        is_correct=True,
                        created_at=now - timedelta(hours=1),
                    ),
                    # 教师自己的测试记录不应混入学生名单
                    Attempt(
                        id="wt",
                        course_id=COURSE_ID,
                        question_id="q_arp",
                        user_key="teacher",
                        chapter_id="ch2",
                        answer="A",
                        is_correct=True,
                        created_at=now,
                    ),
                    # 仅做过子网计算训练的学生也应出现在 /analytics/students 中
                    SubnetDrillAttempt(
                        id="d1",
                        course_id=COURSE_ID,
                        user_key="stu_drill",
                        ip="192.168.10.137",
                        prefix=27,
                        is_correct=True,
                        error_type=None,
                        created_at=now,
                    ),
                ]
            )
            await session.commit()

        wb = (await client.get("/api/v2/practice/wrongbook", params={"user_key": "demo_user"})).json()
        assert wb["unresolved"] == 1
        assert wb["solved"] == 1
        assert wb["items"][0]["question_id"] == "q_arp"
        assert wb["items"][0]["last_answer"] == "A"
        assert wb["items"][0]["expected"] == "B"
        assert isinstance(wb["items"][0]["options"], list)
        assert wb["solved_items"][0]["question_id"] == "q_tcp"

        students = (await client.get("/api/v2/analytics/students")).json()
        keys = {row["user_key"] for row in students["items"]}
        assert "teacher" not in keys
        assert "stu_drill" in keys
        assert "demo_user" in keys

