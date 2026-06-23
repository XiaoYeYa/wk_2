from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MW_VAR_DIR"] = tempfile.mkdtemp(prefix="mw_lesson_gen_test_")

from app.core.llm_client import LLMNotConfigured  # noqa: E402
from app.lesson_agent import (  # noqa: E402
    _custom_block, _custom_questions, stream_lesson_agent)
from app.lesson_generation import (  # noqa: E402
    REF_KNOWLEDGE, build_lesson_prompt, generate_lesson_draft)
from app.server import create_app  # noqa: E402
from app.storage import auth, library, lessons  # noqa: E402


class FakeClient:
    configured = True

    def __init__(self, reply: str):
        self.reply = reply
        self.messages = None

    def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


class LessonGenerationTests(unittest.TestCase):
    def test_prompt_requires_topic(self):
        with self.assertRaises(ValueError):
            build_lesson_prompt({}, "zh")

    def test_generation_cleans_fence_and_extracts_title(self):
        fake = FakeClient("```markdown\n# 勾股定理教学设计\n\n## 教学目标\n理解面积关系。\n```")
        result = generate_lesson_draft({
            "topic": "勾股定理",
            "subject": "数学",
            "grade": "初二",
            "duration": "45 分钟",
        }, lang="zh", client=fake)

        self.assertEqual(result["title"], "勾股定理教学设计")
        self.assertTrue(result["markdown"].startswith("# 勾股定理教学设计"))
        self.assertNotIn("```", result["markdown"])
        self.assertEqual(result["meta"]["grade"], "初二")
        self.assertIn("数学", result["meta"]["tags"])
        self.assertIn("45 分钟", fake.messages[1]["content"])

    def test_unconfigured_client_is_rejected(self):
        class DisabledClient:
            configured = False

        with self.assertRaises(LLMNotConfigured):
            generate_lesson_draft({"topic": "极限"}, client=DisabledClient())


class FakeStreamClient:
    """按系统提示判定当前处于哪一步,逐字符流式返回相应的 JSON / Markdown。"""
    configured = True

    def __init__(self, exercise_id: str):
        self.eid = exercise_id

    def chat_stream(self, messages, **kwargs):
        sysmsg = messages[0]["content"]
        if "教学设计师" in sysmsg:
            out = "分析。\n```json\n" + json.dumps({
                "knowledge_points": [{"name": "勾股定理", "is_new": False},
                                     {"name": "勾股定理的逆定理", "is_new": True}],
                "question_usage": [{"id": self.eid, "usage": "例题"}],
            }, ensure_ascii=False) + "\n```"
        elif "学科专家" in sysmsg:
            out = "思路。\n```json\n" + json.dumps({
                "knowledge_points": [{"name": "勾股定理的逆定理", "content": "逆定理讲解"}],
            }, ensure_ascii=False) + "\n```"
        else:
            out = ("# 勾股定理（面积法）\n## 教学目标\n### 本课知识点总览\n"
                   "- 【知识点:勾股定理】：a^2+b^2=c^2\n- 【知识点:勾股定理的逆定理】：判定直角\n"
                   "## 教学过程\n见 【题目:" + self.eid + "】，另 【题目:ex_FAKE】。\n## 作业设计\nz\n")
        for ch in out:
            yield ch


class LessonAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        create_app()
        lessons.upsert_knowledge_point("勾股定理", "已有人工讲解，不应被覆盖。")
        tb = library.create_textbook({"title": "测试教材", "subject": "数学"})
        ex = library.create_exercise({
            "textbook_id": tb["id"], "exercise_no": "9.1", "page_no": 7,
            "question": "直角三角形两直角边为3、4，求斜边。", "tags": ["勾股定理"]})
        library.add_solution(ex["id"], "由 $a^2+b^2=c^2$ 得 5。", status="published")
        cls.eid = ex["id"]

    def _run(self):
        payload = {"topic": "勾股定理", "subject": "数学",
                   "reference_exercise_ids": [self.eid], "lang": "zh"}
        events = list(stream_lesson_agent(payload, "zh", FakeStreamClient(self.eid)))
        done = [e for e in events if e["type"] == "lesson_done"]
        self.assertTrue(done, "agent 未产出 lesson_done")
        return events, done[0]["result"]

    def test_agent_streams_four_steps_with_thinking(self):
        events, _ = self._run()
        starts = [e["key"] for e in events if e["type"] == "step_start"]
        self.assertEqual(starts, ["plan", "kp", "draft", "review"])
        self.assertEqual(len([e for e in events if e["type"] == "step_done"]), 4)
        self.assertTrue(any(e["type"] == "thinking" and e["content"] for e in events))

    def test_agent_prunes_fake_question_and_keeps_real(self):
        _, result = self._run()
        self.assertIn(self.eid, result["referenced_questions"])
        self.assertNotIn("ex_FAKE", result["markdown"])

    def test_agent_persists_new_kp_without_overwriting_existing(self):
        _, result = self._run()
        self.assertIn("勾股定理的逆定理", result["created_knowledge_points"])
        # 已有人工知识点内容必须保持不变
        self.assertEqual(lessons.get_kp_by_name("勾股定理")["content"], "已有人工讲解，不应被覆盖。")
        # 引用的知识点都在正文里
        self.assertIn("勾股定理", REF_KNOWLEDGE.findall(result["markdown"]))

    def test_agent_rejects_unconfigured_client(self):
        class Disabled:
            configured = False

        events = list(stream_lesson_agent({"topic": "极限"}, "zh", Disabled()))
        self.assertEqual(events[-1]["type"], "lesson_error")


class CustomQuestionParseTests(unittest.TestCase):
    def test_list_input_is_trimmed_and_deduped(self):
        self.assertEqual(
            _custom_questions({"custom_questions": ["  q1 ", "q2", "q1", ""]}),
            ["q1", "q2"])

    def test_blank_line_separates_multi_line_questions(self):
        out = _custom_questions({"custom_questions": "题1 第一行\n第二行\n\n题2\n\n\n题3"})
        self.assertEqual(out, ["题1 第一行\n第二行", "题2", "题3"])

    def test_single_block_falls_back_to_per_line(self):
        self.assertEqual(_custom_questions({"custom_questions": "行1\n行2"}), ["行1", "行2"])

    def test_caps_at_twelve(self):
        many = "\n\n".join(f"q{i}" for i in range(30))
        self.assertEqual(len(_custom_questions({"custom_questions": many})), 12)

    def test_block_empty_when_no_customs(self):
        self.assertEqual(_custom_block([], "zh"), "")


class CustomQuestionAgentTests(unittest.TestCase):
    """手填参考题(无 ID)须被原样写进教案,且不被题目引用校验剔除。"""
    MARK = "UNIQUEMARK_勾股_3和4_求斜边"

    def setUp(self):
        create_app()

    def _client(self):
        class EchoBase:
            configured = True

            def chat_stream(self, messages, **kwargs):
                sysmsg, user = messages[0]["content"], messages[1]["content"]
                if "教学设计师" in sysmsg:
                    out = ('a\n```json\n{"knowledge_points":[{"name":"勾股定理"}],'
                           '"question_usage":[]}\n```')
                elif "学科专家" in sysmsg:
                    out = '```json\n{"knowledge_points":[]}\n```'
                else:  # draft / review:把收到的上下文(含手填题)回显进正文
                    out = ("# 教案\n## 教学目标\n### 本课知识点总览\n"
                           "- 【知识点:勾股定理】：a^2+b^2=c^2\n## 教学过程\n"
                           + user + "\n## 作业设计\nz\n")
                for ch in out:
                    yield ch
        return EchoBase()

    def test_custom_question_text_reaches_markdown(self):
        payload = {"topic": "勾股定理", "custom_questions": self.MARK + "。", "lang": "zh"}
        result = [e for e in stream_lesson_agent(payload, "zh", self._client())
                  if e["type"] == "lesson_done"][0]["result"]
        self.assertIn(self.MARK, result["markdown"])
        self.assertEqual(result["referenced_questions"], [])  # 手填题无 ID,不计入题库引用


class LessonGenerationEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.client = cls.app.test_client()
        teacher = auth.create_user(
            "lesson_teacher", "lesson_teacher@example.com", "pass1234", role="teacher")
        student = auth.create_user(
            "lesson_student", "lesson_student@example.com", "pass1234", role="student")
        cls.teacher_token = auth.create_session(teacher["user"]["id"])
        cls.student_token = auth.create_session(student["user"]["id"])

    @staticmethod
    def _headers(token):
        return {"Authorization": f"Bearer {token}"}

    def test_teacher_can_generate_preview_but_student_cannot(self):
        generated = {
            "title": "函数单调性",
            "markdown": "# 函数单调性\n\n## 教学目标\n理解单调性。",
            "content_type": "markdown",
            "meta": {"title": "函数单调性", "grade": "高一", "tags": ["函数单调性"]},
        }
        with patch("app.server.generate_lesson_draft", return_value=generated):
            student_resp = self.client.post(
                "/api/lessons/generate",
                headers=self._headers(self.student_token),
                json={"topic": "函数单调性", "lang": "zh"},
            )
            teacher_resp = self.client.post(
                "/api/lessons/generate",
                headers=self._headers(self.teacher_token),
                json={"topic": "函数单调性", "lang": "zh"},
            )

        self.assertEqual(student_resp.status_code, 403)
        self.assertEqual(teacher_resp.status_code, 200)
        self.assertEqual(teacher_resp.get_json()["title"], "函数单调性")

    def test_static_page_uses_backend_pdf_export(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "lessons.html").read_text(
            encoding="utf-8")
        self.assertIn('id="exportPdf"', html)
        # 导出改为请求后端生成的 PDF,不再走浏览器打印
        self.assertIn("/export.pdf", html)
        self.assertNotIn("window.print()", html)


if __name__ == "__main__":
    unittest.main()
