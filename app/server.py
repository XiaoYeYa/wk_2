"""Flask 应用工厂与全部 API 路由。

事件协议按"工具调用流"设计(AGTOOLS 风格):SSE 推送 tool_call /
tool_result / token / pipeline_done 事件。当前版本移除了 Manim 动画入口,把
ProofGraph 的后处理改成 MathScene/Exposition:对象表、图示、节点细节、追溯。

生成任务经 run_manager 在后台线程执行:POST messages 的 SSE 只是转播,
断线/刷新不中断生成;GET run/stream 可重放并续接进行中任务的事件流。
"""
from __future__ import annotations

import base64
import json
import os
from io import BytesIO
from pathlib import Path

from flask import Flask, Response, abort, g, jsonify, request, send_file, send_from_directory

from app.concept_learning import stream_concept_learning
from app.core.config import VAR_DIR, MUTABLE_KEYS, SECRET_KEYS, get_settings, temporary_lang
from app.core.config import lang as ui_lang
from app.core.config import public_settings, update_settings
from app.core.llm_client import LLMClient, LLMNotConfigured, content_with_images, extract_json
from app.exposition import build_math_scene, build_study_view
from app.intent_triage import (CHAT, CONCEPT_LEARNING, CONCEPT_QUESTION,
                               SOLVE_PROBLEM, classify_intent_text,
                               explicit_learning_topic)
from app.ir import GraphPatch, ProofGraph, apply_patch, new_id
from app.pipeline import debug_node, run_pipeline, synthesize_solution, trace_node
from app.lesson_agent import stream_lesson_agent
from app.lesson_generation import generate_lesson_draft
from app.lesson_import import import_file
from app.lesson_pdf import render_lesson_pdf
from app.run_manager import RunCancelled, active_run, start_run
from app.storage import auth
from app.storage import db
from app.storage import lessons
from app.storage import library
from app.validators import validate_all

# 仅管理员可改的 LLM/渲染配置;普通用户的设置接口只允许改 lang。
ADMIN_SETTING_KEYS = MUTABLE_KEYS - {"lang"}

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"

PROBLEM_HINTS = (
    "证明", "求", "谱", "算子", "spectrum", "operator", "prove", "\\", "∈",
    "ℓ", "lim", "极限", "矩阵", "空间", "勾股", "毕达哥拉斯", "直角三角形",
    "面积法", "Pythagorean", "right triangle",
    # 通用数学触发词:让任意证明/求解题都能进入结构化流水线
    "无理数", "有理数", "整数", "实数", "复数", "素数", "质数", "整除", "因子",
    "完备", "完备性", "收敛", "发散", "连续", "可微", "可导", "可积", "有界",
    "单调", "稠密", "可数", "不可数", "归纳", "反证", "存在", "唯一", "任意",
    "定理", "引理", "推论", "不等式", "等式", "恒等式", "数列", "级数", "函数",
    "集合", "子集", "映射", "群", "环", "域", "向量", "线性", "微分", "积分",
    "导数", "supremum", "infimum", "上确界", "下确界", "irrational", "rational",
    "converge", "continuous", "theorem", "lemma", "prime", "induction",
)

# 强触发:含这些词基本可断定是题目,直接进入流水线(不需要凑够 2 个提示词)
STRONG_PROBLEM_TRIGGERS = (
    "证明", "求证", "试证", "证：", "证:", "求解", "解方程", "prove that",
    "prove ", "show that", "证明：", "求证：",
)

# 关键词启发式漏判时,用 LLM 兜底判定"是否是题"(覆盖任意数学领域,偏向判题)。
PROBLEM_TRIAGE_SYSTEM_ZH = (
    "你是数学题判别器。判断用户输入是否是一道需要求解、证明、计算或作答的数学题。\n"
    "判 true 的范围覆盖一切数学领域:代数、数论、组合、概率、分析、几何、线性代数、微积分、"
    "离散数学、算法复杂度与递归式(如 T(n)=2T(2n/3)+log n)、最优化、逻辑等;无论用中文、英文"
    "还是纯公式表述,只要存在要解决的数学任务,都判 true。\n"
    "判 false 仅限明显不是数学题的输入:问候/寒暄、与解题无关的闲聊、对网站功能或设置的提问、"
    "询问你的身份等。\n"
    "拿不准时一律判 true(宁可多触发工作流,也绝不漏掉真题)。\n"
    '只输出一个 JSON 对象:{"is_problem": true 或 false}'
)
PROBLEM_TRIAGE_SYSTEM_EN = (
    "You are a math-problem detector. Decide whether the user's input is a math problem to "
    "solve, prove, compute, or answer.\n"
    "Answer true for ANY area of math: algebra, number theory, combinatorics, probability, "
    "analysis, geometry, linear algebra, calculus, discrete math, algorithmic complexity and "
    "recurrences (e.g. T(n)=2T(2n/3)+log n), optimization, logic, etc. Regardless of whether it "
    "is written in English, Chinese, or pure notation — if there is a math task to solve, answer true.\n"
    "Answer false only for clearly non-problem input: greetings, small talk, questions about the "
    "website/settings, or questions about who you are.\n"
    "When unsure, answer true (prefer over-triggering the workflow rather than dropping a real problem).\n"
    'Output ONLY one JSON object: {"is_problem": true or false}'
)

CHAT_SYSTEM = (
    "你是 MathWeaver 的数学助手,擅长把数学证明解释成图谱、对象表、图示与追溯。"
    "回答简洁、面向学生。当前会话可能已生成证明图谱,用户的问题可结合图谱内容回答。"
)

DIRECT_SOLUTION_SYSTEM_ZH = (
    "你是 MathWeaver 的数学解答器。请直接给出完整、严谨、适合学生阅读的中文解答。"
    "要求: 1) 先列清题目条件和目标; 2) 按小问分段作答; 3) 推导步骤要连续,不要跳步; "
    "4) 公式使用 LaTeX,行内用 $...$,独立公式用 $$...$$; 5) 只输出解答正文 Markdown,不要输出 JSON,不要提及系统或建图失败。"
)
DIRECT_SOLUTION_SYSTEM_EN = (
    "You are MathWeaver's math solver. Give a complete, rigorous solution that is easy for a student to read. "
    "Requirements: 1) list the given conditions and goals first; 2) answer each sub-question in order; "
    "3) keep the derivation continuous without skipping key steps; 4) use LaTeX for formulas, inline $...$ "
    "and display $$...$$; 5) output only the Markdown solution, no JSON and no mention of system or graph-planning failure."
)

VISION_TRIAGE_SYSTEM_ZH = (
    "你是数学题识别器,负责判断用户发来的图片是否包含一道(或多道)数学题,并在是题目时完整转写。\n"
    "判定 is_problem=true 的标准:只要图片中存在需要求解/证明/计算/作答的数学内容——"
    "印刷体或手写题目、几何图、函数图像、应用题、选择/填空题、习题或试卷截图等,都算题目。\n"
    "判定 is_problem=false 的标准:图片与可解答的数学任务无关——例如风景照、随手拍、表情包、"
    "聊天截图、纯文字闲聊、与数学无关的图片。\n"
    "拿不准时:只要含有数学符号、公式、几何图形,或看起来像作业/考试题,一律判为 true(宁可多触发,不要漏掉真题)。\n"
    "当 is_problem=true 时,把题目完整转写到 problem 字段:题干文字、全部公式(LaTeX 用 $...$ 或 $$...$$)、"
    "图形关键信息用简短文字描述;若用户附有文字说明,与图片内容合并。problem 只放题目正文,不要解题、不要解释、不要标题。\n"
    "当 is_problem=false 时,problem 留空字符串。\n"
    '只输出一个 JSON 对象:{"is_problem": true 或 false, "problem": "转写后的题目正文或空串"}'
)
VISION_TRIAGE_SYSTEM_EN = (
    "You are a math-problem detector. Decide whether the user's image(s) contain a math problem, "
    "and transcribe it when they do.\n"
    "Set is_problem=true if the image contains anything to solve/prove/compute/answer — a printed or "
    "handwritten problem, a geometry figure, a function plot, a word problem, multiple-choice or "
    "fill-in-the-blank items, or a screenshot of an exercise/exam.\n"
    "Set is_problem=false if the image is unrelated to any solvable math task — e.g. a photo, scenery, "
    "a meme, a chat screenshot, or plain non-math text.\n"
    "When unsure: if there are math symbols, formulas, geometry, or it looks like homework/exam content, "
    "answer true (prefer over-triggering rather than dropping a real problem).\n"
    "When is_problem=true, transcribe the full problem into the 'problem' field: all text, formulas in "
    "LaTeX ($...$ / $$...$$), and brief descriptions of figures. Merge any user caption with the image "
    "content. Put ONLY the problem text there — no solution, no commentary, no headings.\n"
    "When is_problem=false, leave 'problem' as an empty string.\n"
    'Output ONLY one JSON object: {"is_problem": true or false, "problem": "transcribed text or empty"}'
)


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _answer_lang(body: dict) -> str | None:
    return "zh" if body.get("answer_lang") == "zh" or body.get("force_zh") else None


def looks_like_problem(text: str) -> bool:
    low = text.lower()
    if any(t.lower() in low for t in STRONG_PROBLEM_TRIGGERS):
        return True
    # "实数集合是完备的"这类短命题也应进入流水线:长度阈值放宽到 6
    return len(text) > 6 and sum(1 for h in PROBLEM_HINTS if h.lower() in low) >= 2


def llm_is_problem_text(text: str) -> bool:
    """用 LLM 判定文字输入是否为数学题(任意领域)。仅在关键词启发式漏判后兜底调用。

    偏向判题:模型返回的不是合法 JSON、或判定调用出错时,一律按"是题"处理,
    确保"只要是题就走工作流、绝不漏触发"。LLM 未配置时返回 False(交回启发式结论)。
    """
    if len(text.strip()) < 2:
        return False
    client = LLMClient()
    if not client.configured:
        return False
    system = PROBLEM_TRIAGE_SYSTEM_EN if ui_lang() == "en" else PROBLEM_TRIAGE_SYSTEM_ZH
    try:
        data = client.complete_json(system, text, heavy=False, max_tokens=200)
    except (ValueError, RuntimeError, LLMNotConfigured):
        return True
    if isinstance(data, dict):
        return bool(data.get("is_problem", True))
    return True


def classify_problem_text(text: str) -> bool:
    """综合判定文字输入是否为数学题:关键词命中即是题,否则 LLM 兜底(偏向判题)。"""
    if looks_like_problem(text):
        return True
    return llm_is_problem_text(text)


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    db.init_db()
    auth.init_auth()
    # 历史遗留(无归属)会话划归初始管理员,避免旧数据丢失
    admins = [u for u in auth.list_users() if u["role"] == "admin"]
    if admins:
        db.claim_orphan_conversations(admins[0]["id"])
    library.init_library()
    lessons.init_lessons()
    uploads_dir = VAR_DIR / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- 鉴权基础设施

    # /api 下需要登录的边界;登录/注册与页面/静态资源放行。
    PUBLIC_API = {"/api/auth/login", "/api/auth/register"}

    def _bearer() -> str:
        h = request.headers.get("Authorization", "")
        if h.startswith("Bearer "):
            return h[7:].strip()
        return request.args.get("token", "").strip()

    @app.before_request
    def _auth_gate():
        if request.method == "OPTIONS":
            return None
        path = request.path
        if not path.startswith("/api/"):
            return None  # 页面 / /static / /uploads:前端自行引导登录
        if path in PUBLIC_API:
            return None
        if os.environ.get("MW_TEST_AUTH_BYPASS", "").lower() in ("1", "true", "yes"):
            # Test-only bypass: run_all.py exercises API flows without login.
            users = auth.list_users()
            g.user = next((u for u in users if u["role"] == "admin"), users[0])
            return None
        user = auth.session_user(_bearer())
        if not user:
            return jsonify({"error": "未登录或登录已过期", "code": "unauthorized"}), 401
        g.user = user
        return None

    @app.errorhandler(403)
    def _forbidden(e):
        return jsonify({"error": getattr(e, "description", "无权限"),
                        "code": "forbidden"}), 403

    @app.errorhandler(404)
    def _not_found(e):
        # API 路径统一返回 JSON,避免前端 r.json() 解析 HTML 404 出错;页面走默认。
        if request.path.startswith("/api/"):
            return jsonify({"error": "资源不存在", "code": "not_found"}), 404
        return e

    def require_teacher():
        if g.user["role"] not in ("teacher", "admin"):
            abort(403, "需要教师权限才能执行此操作")

    def require_admin():
        if g.user["role"] != "admin":
            abort(403, "需要管理员权限")

    def _conv_guard(conv_id: str):
        """会话隔离:仅本人(或管理员)可访问其会话。"""
        owner = db.conversation_owner(conv_id)
        if owner is None and not db.conversation_exists(conv_id):
            abort(404)
        if owner != g.user["id"] and g.user["role"] != "admin":
            abort(403, "无权访问该会话")

    def _graph_guard(graph_id: str):
        conv = db.graph_conv(graph_id)
        if conv is None:
            abort(404)
        _conv_guard(conv)

    def _est_tokens(*texts: str) -> int:
        """无法从中转站可靠拿到 token 数,按字符近似估算(≈4 字符/token)。"""
        return max(1, sum(len(t or "") for t in texts) // 4)

    # ------------------------------------------------------------- 认证 API

    def _req_en(body: dict) -> bool:
        lang = (body or {}).get("lang")
        if lang in ("en", "zh"):
            return lang == "en"
        return ui_lang() == "en"

    @app.post("/api/auth/register")
    def auth_register():
        b = request.json or {}
        loc = b.get("lang") if b.get("lang") in ("en", "zh") else None
        res = auth.create_user(b.get("username", ""), b.get("email", ""),
                               b.get("password", ""), role="student", locale=loc)
        if not res.get("ok"):
            en = _req_en(b)
            return jsonify({"error": res.get("error", "Registration failed" if en else "注册失败")}), 400
        user = res["user"]
        token = auth.create_session(user["id"])
        return jsonify({"token": token, "user": user})

    @app.post("/api/auth/login")
    def auth_login():
        b = request.json or {}
        en = _req_en(b)
        user = auth.verify_login(b.get("identifier", ""), b.get("password", ""))
        if user and user.get("_disabled"):
            return jsonify({"error": ("Account disabled — contact an admin"
                                      if en else "账号已被禁用,请联系管理员")}), 403
        if not user:
            return jsonify({"error": ("Invalid username/email or password"
                                      if en else "用户名/邮箱或密码错误")}), 401
        token = auth.create_session(user["id"])
        return jsonify({"token": token, "user": user})

    @app.post("/api/auth/logout")
    def auth_logout():
        auth.delete_session(_bearer())
        return jsonify({"ok": True})

    @app.get("/api/auth/me")
    def auth_me():
        return jsonify({"user": g.user, "llm_configured": LLMClient().configured})

    # ------------------------------------------------------------- 管理后台 API

    @app.get("/api/admin/stats")
    def admin_stats():
        require_admin()
        return jsonify({"stats": auth.stats(), "usage": auth.usage_by_day(14)})

    @app.get("/api/admin/users")
    def admin_users():
        require_admin()
        return jsonify(auth.list_users())

    @app.post("/api/admin/users/<uid>/role")
    def admin_set_role(uid):
        require_admin()
        role = (request.json or {}).get("role", "")
        if uid == g.user["id"] and role != "admin":
            return jsonify({"error": "不能取消自己的管理员身份"}), 400
        if not auth.set_role(uid, role):
            return jsonify({"error": "角色无效或用户不存在"}), 400
        return jsonify({"ok": True, "user": auth.get_user(uid)})

    @app.post("/api/admin/users/<uid>/active")
    def admin_set_active(uid):
        require_admin()
        active = bool((request.json or {}).get("active", True))
        if uid == g.user["id"] and not active:
            return jsonify({"error": "不能禁用自己"}), 400
        if not auth.set_active(uid, active):
            return jsonify({"error": "用户不存在"}), 400
        return jsonify({"ok": True, "user": auth.get_user(uid)})

    @app.delete("/api/admin/users/<uid>")
    def admin_delete_user(uid):
        require_admin()
        if uid == g.user["id"]:
            return jsonify({"error": "不能删除自己"}), 400
        target = auth.get_user(uid)
        if target and target["role"] == "admin" and auth.count_admins() <= 1:
            return jsonify({"error": "不能删除最后一个管理员"}), 400
        auth.delete_user(uid)
        return jsonify({"ok": True})

    @app.get("/api/admin/settings")
    def admin_get_settings():
        require_admin()
        s = get_settings()
        out = {k: s.get(k) for k in MUTABLE_KEYS if k not in SECRET_KEYS}
        out["llm_api_key_set"] = bool(s.get("llm_api_key"))
        out["llm_configured"] = bool(s.get("llm_base_url") and s.get("llm_api_key"))
        return jsonify(out)

    @app.post("/api/admin/settings")
    def admin_post_settings():
        require_admin()
        patch = {k: v for k, v in (request.json or {}).items()
                 if k in ADMIN_SETTING_KEYS}
        update_settings(patch)
        return jsonify(public_settings())

    @app.post("/api/admin/account")
    def admin_update_account():
        require_admin()
        b = request.json or {}
        current = b.get("current_password", "")
        if not current:
            return jsonify({"error": "请填写当前密码以确认身份"}), 400
        new_pw = (b.get("new_password") or "").strip() or None
        res = auth.update_profile(
            g.user["id"],
            current,
            username=b.get("username"),
            email=b.get("email"),
            new_password=new_pw,
        )
        if not res.get("ok"):
            return jsonify({"error": res.get("error", "更新失败")}), 400
        return jsonify({"ok": True, "user": res["user"],
                        "unchanged": bool(res.get("unchanged"))})

    # ------------------------------------------------------------- 页面

    @app.get("/")
    def index():
        return send_file(STATIC_DIR / "index.html")

    @app.get("/login")
    def login_page():
        return send_file(STATIC_DIR / "login.html")

    @app.get("/admin")
    def admin_page():
        return send_file(STATIC_DIR / "admin.html")

    @app.get("/library")
    def library_page():
        return send_file(STATIC_DIR / "library.html")

    # ------------------------------------------------------------- 教材题解库 API

    @app.get("/api/library/subjects")
    def lib_subjects():
        return jsonify(library.list_subjects())

    @app.get("/api/library/textbooks")
    def lib_textbooks():
        return jsonify(library.list_textbooks(
            keyword=request.args.get("keyword", "").strip(),
            subject=request.args.get("subject", "").strip(),
            isbn=request.args.get("isbn", "").strip(),
            sort=request.args.get("sort", "answers")))

    @app.get("/api/library/textbooks/<tb_id>")
    def lib_textbook(tb_id):
        book = library.get_textbook(tb_id)
        if not book:
            return jsonify({"error": "教材不存在"}), 404
        return jsonify(book)

    @app.get("/api/library/exercises")
    def lib_exercises():
        return jsonify(library.list_exercises(
            textbook_id=request.args.get("textbook_id", "").strip(),
            chapter_id=request.args.get("chapter_id", "").strip(),
            page_no=request.args.get("page_no", default=None, type=int),
            keyword=request.args.get("keyword", "").strip(),
            verified_only=request.args.get("verified_only") == "1"))

    @app.get("/api/library/exercises/<ex_id>")
    def lib_exercise(ex_id):
        ex = library.get_exercise(ex_id)
        if not ex:
            return jsonify({"error": "题目不存在"}), 404
        # 反向引用:这道题被哪些(已发布)教案引用
        ex["lesson_refs"] = lessons.plans_referencing("question", ex_id, published_only=True)
        return jsonify(ex)

    @app.post("/api/library/solutions/<sol_id>/vote")
    def lib_vote(sol_id):
        delta = 1 if (request.json or {}).get("delta", 1) >= 0 else -1
        result = library.vote_solution(sol_id, delta)
        if not result:
            return jsonify({"error": "题解不存在"}), 404
        return jsonify(result)

    @app.post("/api/library/exercises/<ex_id>/ask")
    def lib_ask(ex_id):
        """问 AI:为该题创建(或复用)会话并返回跳转信息,由前端带参跳到聊天页。"""
        prepared = library.ask_prompt(ex_id)
        if not prepared:
            return jsonify({"error": "题目不存在"}), 404
        title, prompt, images = prepared
        # 题面含图片:强制走多模态识图;实际视觉能力由当前模型/中转站决定。
        if images:
            s = get_settings()
            if not (s.get("llm_base_url") and s.get("llm_api_key")):
                return jsonify({
                    "error": "该题目包含图片,识图解题需先配置 LLM base_url 和 api_key。",
                    "code": "llm_not_configured"}), 400
        ex = library.get_exercise(ex_id)
        uid = g.user["id"]
        conv_id = ex.get("ai_conv_id")
        # 复用条件:会话仍存在且归当前用户所有(题库共享,但会话按用户隔离)
        if conv_id and not (db.conversation_exists(conv_id)
                            and db.conversation_owner(conv_id) == uid):
            conv_id = None
        if not conv_id:
            conv_id = db.create_conversation(title, user_id=uid)["id"]
            library.link_conversation(ex_id, conv_id)
        asked = bool(db.list_messages(conv_id))  # 已问过则只跳转不重发
        return jsonify({"conv_id": conv_id, "prompt": prompt,
                        "images": images, "asked": asked})

    @app.get("/api/library/exercises/<ex_id>/graph")
    def lib_exercise_graph(ex_id):
        """题目内联证明图谱(题库共享内容,任意登录用户可看)。"""
        gid = library.exercise_graph_id(ex_id)
        if not gid:
            return jsonify({"error": "该题尚无 AI 图谱", "code": "no_graph"}), 404
        g = db.get_graph(gid)
        if not g:
            return jsonify({"error": "图谱不存在", "code": "no_graph"}), 404
        graph = ProofGraph.from_dict(g)
        return jsonify({"graph": g, "graph_id": gid, "depths": graph.topo_depths(),
                        "study": build_study_view(graph), "validation": validate_all(graph)})

    # ------------------------------------------------------------- 教材题解库 · 管理(教师)

    @app.post("/api/library/subjects")
    def lib_create_subject():
        require_teacher()
        s = library.create_subject((request.json or {}).get("name", ""))
        if not s:
            return jsonify({"error": "学科名不能为空"}), 400
        return jsonify(s)

    @app.post("/api/library/textbooks")
    def lib_create_textbook():
        require_teacher()
        return jsonify(library.create_textbook(request.json or {}))

    @app.put("/api/library/textbooks/<tb_id>")
    def lib_update_textbook(tb_id):
        require_teacher()
        book = library.update_textbook(tb_id, request.json or {})
        if not book:
            return jsonify({"error": "教材不存在"}), 404
        return jsonify(book)

    @app.delete("/api/library/textbooks/<tb_id>")
    def lib_delete_textbook(tb_id):
        require_teacher()
        library.delete_textbook(tb_id)
        return jsonify({"ok": True})

    @app.post("/api/library/textbooks/<tb_id>/chapters")
    def lib_create_chapter(tb_id):
        require_teacher()
        ch = library.create_chapter(tb_id, request.json or {})
        if not ch:
            return jsonify({"error": "教材不存在"}), 404
        return jsonify(ch)

    @app.put("/api/library/chapters/<ch_id>")
    def lib_update_chapter(ch_id):
        require_teacher()
        if not library.update_chapter(ch_id, request.json or {}):
            return jsonify({"error": "章节不存在或无更新"}), 400
        return jsonify({"ok": True})

    @app.delete("/api/library/chapters/<ch_id>")
    def lib_delete_chapter(ch_id):
        require_teacher()
        library.delete_chapter(ch_id)
        return jsonify({"ok": True})

    @app.post("/api/library/exercises")
    def lib_create_exercise():
        require_teacher()
        ex = library.create_exercise(request.json or {})
        if not ex:
            return jsonify({"error": "所属教材不存在"}), 400
        return jsonify(ex)

    @app.put("/api/library/exercises/<ex_id>")
    def lib_update_exercise(ex_id):
        require_teacher()
        ex = library.update_exercise(ex_id, request.json or {})
        if not ex:
            return jsonify({"error": "题目不存在"}), 404
        return jsonify(ex)

    @app.delete("/api/library/exercises/<ex_id>")
    def lib_delete_exercise(ex_id):
        require_teacher()
        library.delete_exercise(ex_id)
        return jsonify({"ok": True})

    @app.post("/api/library/exercises/<ex_id>/solutions")
    def lib_add_solution(ex_id):
        require_teacher()
        b = request.json or {}
        sol = library.add_solution(
            ex_id, content=b.get("content", ""), kind=b.get("kind", "teacher"),
            author=b.get("author") or g.user["username"],
            status=b.get("status", "published"), verified=bool(b.get("verified")))
        if not sol:
            return jsonify({"error": "题目不存在或解答内容为空"}), 400
        return jsonify(sol)

    @app.post("/api/library/solutions/<sol_id>/status")
    def lib_solution_status(sol_id):
        require_teacher()
        b = request.json or {}
        sol = library.set_solution_status(
            sol_id, status=b.get("status"),
            verified=b.get("verified") if "verified" in b else None)
        if not sol:
            return jsonify({"error": "题解不存在或参数无效"}), 400
        return jsonify(sol)

    @app.delete("/api/library/solutions/<sol_id>")
    def lib_delete_solution(sol_id):
        require_teacher()
        library.delete_solution(sol_id)
        return jsonify({"ok": True})

    # ------------------------------------------------------------- 教案模块

    @app.get("/lessons")
    def lessons_page():
        return send_file(STATIC_DIR / "lessons.html")

    @app.get("/uploads/<path:name>")
    def uploaded_file(name):
        return send_from_directory(uploads_dir, name)

    IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
    VIDEO_EXTS = {"mp4", "webm", "ogg", "mov", "m4v"}

    def _save_upload_image(blob: bytes, ext: str) -> str:
        ext = (ext or "png").lower().lstrip(".")
        if ext not in IMAGE_EXTS:
            ext = "png"
        name = f"{new_id('img')}.{ext}"
        (uploads_dir / name).write_bytes(blob)
        return f"/uploads/{name}"

    def _save_upload_media(blob: bytes, ext: str) -> tuple[str, str]:
        """保存图片或视频,返回 (url, kind)。kind ∈ {image, video}。"""
        ext = (ext or "").lower().lstrip(".")
        if ext in VIDEO_EXTS:
            name = f"{new_id('vid')}.{ext}"
            (uploads_dir / name).write_bytes(blob)
            return f"/uploads/{name}", "video"
        return _save_upload_image(blob, ext), "image"

    _IMG_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                 "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp"}

    def _img_to_data_uri(url: str) -> str | None:
        """把本地 /uploads/<name> 图片读成 base64 data URI,供多模态 LLM 直接识图
        (中转站无法回访本机 URL,必须内联)。只接受本地上传目录下的文件名。"""
        if not url or not isinstance(url, str):
            return None
        name = url.rsplit("/", 1)[-1].split("?", 1)[0]
        p = uploads_dir / name
        if not p.exists() or not p.is_file():
            return None
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else "png"
        mime = _IMG_MIME.get(ext)
        if not mime:
            return None
        try:
            return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode('ascii')}"
        except OSError:
            return None

    def _vision_triage_system() -> str:
        return VISION_TRIAGE_SYSTEM_EN if ui_lang() == "en" else VISION_TRIAGE_SYSTEM_ZH

    def _classify_and_extract_from_images(caption: str, images: list[str]) -> tuple[bool, str, dict]:
        """单次多模态调用:判定图片是否为数学题,并在是题目时完整转写。

        返回 (is_problem, problem_text, meta)。判定为题目时 100% 走证明工作流;
        判定为非题(或解析异常但偏向保守)时由上层转普通对话,不生成图谱。
        为避免漏掉真题:JSON 解析失败时默认按"题目"处理(用整段文本兜底)。
        """
        client = LLMClient()
        if not client.configured:
            raise LLMNotConfigured(
                "识图解题需配置 LLM；demo 模式无法从图片识别题目。" if ui_lang() != "en"
                else "Image problem solving requires LLM; demo mode cannot read images.")
        en = ui_lang() == "en"
        hint = (caption.strip() if caption.strip() else
                ("Decide whether the image(s) contain a math problem; if so, transcribe it."
                 if en else "请判断图片是否为数学题;若是,完整转写题目。"))
        parts: list[dict] = [{"type": "text", "text": hint}]
        loaded = 0
        for u in images:
            data_uri = _img_to_data_uri(u)
            if data_uri:
                parts.append({"type": "image_url", "image_url": {"url": data_uri}})
                loaded += 1
        if loaded == 0:
            raise ValueError(
                "无法读取上传的图片文件" if ui_lang() != "en"
                else "Could not read uploaded image file(s)")
        msgs = [{"role": "system", "content": _vision_triage_system()},
                {"role": "user", "content": parts}]
        raw = client.chat(msgs, heavy=False, temperature=0.1, max_tokens=4096).strip()
        try:
            data = extract_json(raw)
        except ValueError:
            # 模型没按 JSON 输出:把整段当题目转写,偏向触发工作流(真题不漏)。
            return True, raw, {"source_type": "image", "transcription_confidence": 0.2,
                               "uncertain_parts": ["vision model did not return JSON"]}
        if not isinstance(data, dict):
            return True, raw, {"source_type": "image", "transcription_confidence": 0.2,
                               "uncertain_parts": ["vision model returned non-object JSON"]}
        is_problem = bool(data.get("is_problem", True))
        problem = str(data.get("problem") or "").strip()
        try:
            confidence = float(data.get("transcription_confidence", 0.8)
                               if is_problem else 1.0)
        except (TypeError, ValueError):
            confidence = 0.8 if is_problem else 1.0
        meta = {
            "source_type": "mixed" if caption.strip() else "image",
            "transcription_confidence": max(0.0, min(1.0, confidence)),
            "uncertain_parts": [x for x in (data.get("uncertain_parts") or [])
                                if isinstance(x, str)],
        }
        # 判为题目却没给正文:用用户文字兜底,确保真题仍能触发工作流。
        if is_problem and not problem:
            problem = caption.strip()
            meta["transcription_confidence"] = min(meta["transcription_confidence"], 0.4)
            meta["uncertain_parts"].append("problem text was empty; used caption fallback")
        return is_problem, problem, meta

    def _merge_problem_text(caption: str, extracted: str) -> str:
        cap, ext = caption.strip(), extracted.strip()
        if cap and ext:
            if cap in ext or ext in cap:
                return ext if len(ext) >= len(cap) else cap
            return f"{cap}\n\n{ext}"
        return ext or cap

    @app.post("/api/chat/upload")
    def chat_upload():
        """对话框图片上传:任何已登录用户可用(供多模态识图)。仅图片。"""
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"error": "缺少文件"}), 400
        ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
        if ext not in IMAGE_EXTS:
            return jsonify({"error": f"仅支持图片格式:{', '.join(sorted(IMAGE_EXTS))}"}), 400
        return jsonify({"url": _save_upload_image(f.read(), ext), "kind": "image"})

    @app.post("/api/lessons/upload")
    def lessons_upload():
        require_teacher()
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"error": "缺少文件"}), 400
        ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
        if ext not in IMAGE_EXTS:
            return jsonify({"error": f"仅支持图片格式:{', '.join(sorted(IMAGE_EXTS))}"}), 400
        return jsonify({"url": _save_upload_image(f.read(), ext)})

    @app.post("/api/media/upload")
    def media_upload():
        """通用媒体上传(图片 / 视频),供题库与教案编辑器共用。教师可用。"""
        require_teacher()
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"error": "缺少文件"}), 400
        ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
        if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
            return jsonify({"error": f"仅支持图片或视频:{', '.join(sorted(IMAGE_EXTS | VIDEO_EXTS))}"}), 400
        url, kind = _save_upload_media(f.read(), ext)
        return jsonify({"url": url, "kind": kind})

    @app.post("/api/lessons/import")
    def lessons_import():
        """解析上传的教案文件 → Markdown(不直接建档,前端预览确认后再创建)。"""
        require_teacher()
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"error": "缺少文件"}), 400
        result = import_file(f.filename, f.read(), save_image=_save_upload_image)
        status = 200 if result.get("ok") else 422
        return jsonify(result), status

    @app.post("/api/lessons/generate")
    def lessons_generate():
        """按教师填写的约束生成 Markdown 教案草稿，预览确认后再由前端建档。"""
        require_teacher()
        body = request.json or {}
        lang = body.get("lang") if body.get("lang") in ("zh", "en") else ui_lang()
        try:
            result = generate_lesson_draft(body, lang=lang)
        except ValueError as e:
            return jsonify({"error": str(e), "code": "invalid_request"}), 400
        except LLMNotConfigured as e:
            return jsonify({"error": str(e), "code": "llm_not_configured"}), 503
        except RuntimeError as e:
            return jsonify({"error": str(e), "code": "generation_failed"}), 502
        auth.record_usage(
            g.user["id"],
            "lesson_generate",
            _est_tokens(json.dumps(body, ensure_ascii=False)),
            _est_tokens(result["markdown"]),
        )
        return jsonify(result)

    @app.post("/api/lessons/generate/stream")
    def lessons_generate_stream():
        """Agent 式分步生成教案，以 SSE 流式推送进度/思考，最后给出 lesson_done。"""
        require_teacher()
        body = request.json or {}
        lang = body.get("lang") if body.get("lang") in ("zh", "en") else ui_lang()
        uid = g.user["id"]
        in_tokens = _est_tokens(json.dumps(body, ensure_ascii=False))

        def gen():
            for ev in stream_lesson_agent(body, lang=lang):
                if ev.get("type") == "lesson_done":
                    try:
                        auth.record_usage(uid, "lesson_generate", in_tokens,
                                          _est_tokens(ev["result"]["markdown"]))
                    except Exception:  # noqa: BLE001
                        pass
                yield ev

        return _sse_response(gen())

    @app.get("/api/lessons")
    def lessons_list():
        return jsonify(lessons.list_plans(
            status=request.args.get("status", "").strip(),
            keyword=request.args.get("keyword", "").strip(),
            textbook_id=request.args.get("textbook_id", "").strip()))

    @app.post("/api/lessons")
    def lessons_create():
        require_teacher()
        body = request.json or {}
        plan = lessons.create_plan(body.get("meta") or {},
                                   raw_content=body.get("raw_content") or "",
                                   content_type=body.get("content_type") or "markdown",
                                   note=body.get("note") or "新建")
        return jsonify(plan)

    @app.get("/api/lessons/<plan_id>")
    def lessons_get(plan_id):
        plan = lessons.get_plan(plan_id, version=request.args.get("version", type=int))
        if not plan:
            return jsonify({"error": "教案不存在"}), 404
        return jsonify(plan)

    @app.put("/api/lessons/<plan_id>")
    def lessons_update(plan_id):
        require_teacher()
        body = request.json or {}
        plan = lessons.update_plan(plan_id, meta=body.get("meta"),
                                   raw_content=body.get("raw_content"),
                                   content_type=body.get("content_type") or "markdown",
                                   note=body.get("note") or "编辑保存")
        if not plan:
            return jsonify({"error": "教案不存在"}), 404
        return jsonify(plan)

    @app.post("/api/lessons/<plan_id>/status")
    def lessons_status(plan_id):
        require_teacher()
        status = (request.json or {}).get("status", "")
        if not lessons.set_status(plan_id, status):
            return jsonify({"error": "状态无效或教案不存在"}), 400
        return jsonify({"ok": True, "status": status})

    @app.delete("/api/lessons/<plan_id>")
    def lessons_delete(plan_id):
        require_teacher()
        lessons.delete_plan(plan_id)
        return jsonify({"ok": True})

    @app.get("/api/lessons/<plan_id>/versions")
    def lessons_versions(plan_id):
        return jsonify(lessons.list_versions(plan_id))

    @app.get("/api/lessons/<plan_id>/export.pdf")
    def lessons_export_pdf(plan_id):
        """后端直接渲染教案为可下载 PDF(含引用的知识点解释与题目原文)。"""
        plan = lessons.get_plan(plan_id, version=request.args.get("version", type=int))
        if not plan:
            return jsonify({"error": "教案不存在", "code": "not_found"}), 404
        kps, questions = [], []
        seen_kp, seen_q = set(), set()
        for ref in plan.get("references", []):
            rid = ref.get("reference_id")
            if ref.get("reference_type") == "knowledge_point" and rid not in seen_kp:
                seen_kp.add(rid)
                kp = lessons.get_kp_by_name(rid)
                if kp:
                    kps.append(kp)
            elif ref.get("reference_type") == "question" and rid not in seen_q:
                seen_q.add(rid)
                ex = library.get_exercise(rid)
                if ex:
                    sol = next((s.get("content") for s in ex.get("solutions", [])
                                if s.get("status") in ("published", "verified")), None)
                    ex["solution"] = sol
                    questions.append(ex)
        try:
            pdf_bytes = render_lesson_pdf(plan, kps, questions)
        except Exception as e:
            return jsonify({"error": f"PDF 生成失败：{e}", "code": "pdf_failed"}), 500
        safe_title = (plan.get("title") or "lesson").strip() or "lesson"
        return send_file(
            BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=True,
            download_name=f"{safe_title}.pdf")

    @app.post("/api/lessons/check_refs")
    def lessons_check_refs():
        md = (request.json or {}).get("raw_content") or ""
        return jsonify({"problems": lessons.check_references(md),
                        "references": lessons.extract_references(md)})

    @app.get("/api/knowledge")
    def knowledge_list():
        return jsonify(lessons.list_knowledge_points(
            request.args.get("keyword", "").strip()))

    @app.post("/api/knowledge")
    def knowledge_create():
        require_teacher()
        body = request.json or {}
        name = (body.get("name") or "").strip()
        content = body.get("content") or ""
        if not name:
            return jsonify({"error": "请填写知识点名称"}), 400
        try:
            return jsonify(lessons.upsert_knowledge_point(name, content))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    @app.put("/api/knowledge/<path:tag>")
    def knowledge_update(tag):
        require_teacher()
        body = request.json or {}
        content = body.get("content")
        if content is None:
            return jsonify({"error": "缺少 content"}), 400
        name = (body.get("name") or tag).strip()
        if not name:
            return jsonify({"error": "请填写知识点名称"}), 400
        try:
            return jsonify(lessons.upsert_knowledge_point(name, content))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    @app.get("/api/knowledge/<path:tag>")
    def knowledge_detail(tag):
        return jsonify(lessons.knowledge_point(tag))

    # ------------------------------------------------------------- 会话

    @app.get("/api/conversations")
    def conversations():
        return jsonify(db.list_conversations(user_id=g.user["id"]))

    @app.post("/api/conversations")
    def new_conversation():
        title = (request.json or {}).get("title") or "新会话"
        return jsonify(db.create_conversation(title, user_id=g.user["id"]))

    @app.delete("/api/conversations/<conv_id>")
    def del_conversation(conv_id):
        _conv_guard(conv_id)
        db.delete_conversation(conv_id)
        return jsonify({"ok": True})

    @app.get("/api/conversations/<conv_id>/messages")
    def messages(conv_id):
        _conv_guard(conv_id)
        return jsonify(db.list_messages(conv_id))

    @app.get("/api/conversations/<conv_id>/graphs")
    def conv_graphs(conv_id):
        _conv_guard(conv_id)
        return jsonify(db.list_graphs(conv_id))

    @app.get("/api/conversations/<conv_id>/jobs")
    def conv_jobs(conv_id):  # legacy compatibility: animation jobs were removed.
        return jsonify([])

    # ------------------------------------------------------------- 对话(SSE)

    def _sse_response(events):
        return Response(
            (sse(ev) for ev in events),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/conversations/<conv_id>/messages")
    def post_message(conv_id):
        _conv_guard(conv_id)
        body = request.json or {}
        content = (body.get("content") or "").strip()
        mode = body.get("mode", "chat")
        images = [u for u in (body.get("images") or []) if isinstance(u, str)][:6]
        answer_lang = _answer_lang(body)
        if not content and not images:
            return jsonify({"error": "content 不能为空"}), 400
        if images:
            s = get_settings()
            if not (s.get("llm_base_url") and s.get("llm_api_key")):
                return jsonify({"error": "识图需先配置 LLM base_url 和 api_key"}), 400
        if active_run(conv_id):
            return jsonify({"error": "当前会话已有生成任务进行中"}), 409
        uid = g.user["id"]
        db.add_message(conv_id, "user", content,
                       meta={"images": images} if images else None)
        if len(db.list_messages(conv_id)) == 1:
            db.touch_conversation(conv_id, title=(content[:30] or "图片消息"))

        # 路由:
        # - mode=problem 强制走解题工作流;mode=concept 强制概念学习;mode=chat 强制普通对话。
        # - mode=auto 仅作为旧客户端兼容路径;主聊天框不再使用自动识别。
        if images and mode not in ("chat", "concept"):
            imgs = list(images)
            work = lambda emit: _pipeline_with_images_work(conv_id, content, imgs, emit, uid, answer_lang)
        elif mode == "chat":
            work = lambda emit: _chat_work(conv_id, content, emit, uid, answer_lang)
        elif mode == "concept":
            topic = explicit_learning_topic(content) or content
            work = lambda emit: _concept_learning_work(
                conv_id, topic, emit, uid, answer_lang, original_content=content)
        elif mode == "problem":
            work = lambda emit: _pipeline_work(conv_id, content, emit, uid, answer_lang=answer_lang)
        elif mode == "auto":
            work = lambda emit: _auto_text_work(conv_id, content, emit, uid, answer_lang)
        else:
            work = lambda emit: _chat_work(conv_id, content, emit, uid, answer_lang)
        run = start_run(conv_id, work)
        return _sse_response(run.subscribe())

    @app.get("/api/conversations/<conv_id>/run")
    def run_status(conv_id):
        _conv_guard(conv_id)
        run = active_run(conv_id)
        return jsonify({"active": bool(run), "run_id": run.id if run else None})

    @app.post("/api/conversations/<conv_id>/run/cancel")
    def run_cancel(conv_id):
        _conv_guard(conv_id)
        run = active_run(conv_id)
        if not run:
            return jsonify({"cancelled": False, "reason": "无进行中的生成任务"})
        run.cancel()
        return jsonify({"cancelled": True, "run_id": run.id})

    @app.get("/api/conversations/<conv_id>/run/stream")
    def run_stream(conv_id):
        _conv_guard(conv_id)
        run = active_run(conv_id)
        if not run:
            return jsonify({"error": "当前会话没有进行中的生成任务"}), 404
        return _sse_response(run.subscribe(request.args.get("from", default=0, type=int)))

    def _auto_text_work(conv_id: str, content: str, emit, uid: str | None = None,
                        answer_lang: str | None = None):
        """纯文字 auto 路由:意图分流。解题 → 工作流;概念学习 → ConceptAtlas;其它 → 普通对话。

        明确的 "学习:xxx" 会优先进入概念学习,避免概念咨询被过度触发为 ProofGraph。
        """
        en = False if answer_lang == "zh" else ui_lang() == "en"
        label = "Classifying message intent…" if en else "识别消息意图…"
        emit({"type": "tool_call", "name": "classify", "label": label})
        intent = classify_intent_text(
            content,
            looks_like_problem=looks_like_problem,
            llm_is_problem=llm_is_problem_text,
        )
        if en:
            labels = {
                SOLVE_PROBLEM: "Math problem → running the solving workflow.",
                CONCEPT_LEARNING: "Concept learning → building a concept atlas.",
                CONCEPT_QUESTION: "Concept question → building a concept explanation.",
                CHAT: "Chat → answering directly.",
            }
        else:
            labels = {
                SOLVE_PROBLEM: "识别为数学题,进入解题工作流。",
                CONCEPT_LEARNING: "识别为概念学习,生成概念学习图册。",
                CONCEPT_QUESTION: "识别为概念咨询,生成概念讲解。",
                CHAT: "不是数学题,转为普通对话回答。",
            }
        summary = labels.get(intent.intent, labels[CHAT])
        emit({"type": "tool_result", "name": "classify", "summary": summary})
        emit({"type": "intent_result", **intent.to_dict()})
        if intent.intent == SOLVE_PROBLEM:
            prefix_log = [
                {"type": "tool_call", "name": "classify", "label": label},
                {"type": "tool_result", "name": "classify", "summary": summary},
            ]
            _pipeline_work(conv_id, content, emit, uid, prefix_log=prefix_log,
                           answer_lang=answer_lang)
        elif intent.intent in (CONCEPT_LEARNING, CONCEPT_QUESTION):
            _concept_learning_work(conv_id, intent.topic or content, emit, uid,
                                   answer_lang=answer_lang,
                                   original_content=content,
                                   concept_mode=("question" if intent.intent == CONCEPT_QUESTION else "learn"),
                                   prefix_log=[{"type": "tool_call", "name": "classify", "label": label},
                                               {"type": "tool_result", "name": "classify",
                                                "summary": summary}])
        else:
            _chat_work(conv_id, content, emit, uid, answer_lang)

    def _concept_learning_work(conv_id: str, topic: str, emit, uid: str | None = None,
                               answer_lang: str | None = None,
                               original_content: str | None = None,
                               prefix_log: list | None = None,
                               concept_mode: str = "learn"):
        """概念学习工作流:生成 ConceptAtlas + 结构化讲解,复用 token 流式展示。"""
        tool_log = list(prefix_log or [])
        parts: list[str] = []
        atlas = None
        try:
            with temporary_lang(answer_lang):
                for ev in stream_concept_learning(topic, lang=answer_lang, mode=concept_mode):
                    if ev["type"] in ("tool_call", "tool_result"):
                        tool_log.append({k: v for k, v in ev.items() if k not in ("atlas", "markdown")})
                    if ev["type"] == "concept_done":
                        atlas = ev.get("atlas")
                    if ev["type"] == "token":
                        parts.append(ev.get("content", ""))
                    emit(ev)
        except RunCancelled:
            if "".join(parts).strip():
                db.add_message(conv_id, "assistant", "".join(parts).strip(),
                               meta={"kind": "concept", "topic": topic,
                                     "tool_log": tool_log, "atlas": atlas})
            raise
        except Exception as e:  # noqa: BLE001
            msg = ("Concept learning failed: " if ui_lang() == "en"
                   else "概念学习生成失败:") + str(e)
            emit({"type": "pipeline_error", "stage": "concept", "message": msg})
            db.add_message(conv_id, "assistant", msg,
                           meta={"kind": "error", "tool_log": tool_log})
            return
        markdown = "".join(parts).strip()
        if not markdown:
            markdown = ("(failed to generate a concept lesson)" if ui_lang() == "en"
                        else "(未能生成概念讲解)")
        meta = {"kind": "concept", "topic": topic, "tool_log": tool_log,
                "atlas": atlas, "source": original_content or topic}
        db.add_message(conv_id, "assistant", markdown, meta=meta)
        auth.record_usage(uid, "concept", _est_tokens(original_content or topic),
                          _est_tokens(markdown), conv_id)

    def _pipeline_with_images_work(conv_id: str, content: str, images: list[str],
                                   emit, uid: str | None = None,
                                   answer_lang: str | None = None):
        """识图判定 + 转写 → 标准证明流水线(结构图 + 分层解答)。

        是数学题 → 100% 走工作流(图谱 + 节点);非题 → 转普通多模态对话,不生成图谱。
        """
        en = False if answer_lang == "zh" else ui_lang() == "en"
        emit({"type": "tool_call", "name": "read_image",
              "label": ("Reading problem from image(s)…" if en
                        else "识别图片中的题目…")})
        try:
            with temporary_lang(answer_lang):
                is_problem, extracted, vision_meta = _classify_and_extract_from_images(content, images)
        except (LLMNotConfigured, ValueError, RuntimeError) as e:
            emit({"type": "pipeline_error", "stage": "vision", "message": str(e)})
            db.add_message(conv_id, "assistant",
                           f"识图失败:{e}" if not en else f"Vision failed: {e}",
                           meta={"kind": "error"})
            return
        # 图片不是数学题:不生成图谱/节点,转普通多模态对话作答(避免"多余出现")。
        if not is_problem:
            emit({"type": "tool_result", "name": "read_image",
                  "summary": ("No math problem detected; answering in chat (no graph)."
                              if en else "图片不是数学题,转为普通对话回答(不生成图谱)。")})
            _chat_work(conv_id, content, emit, uid, answer_lang)
            return
        if not extracted.strip():
            msg = ("No math problem found in the image(s)." if en
                   else "未能从图片中识别出数学题目。")
            emit({"type": "pipeline_error", "stage": "vision", "message": msg})
            db.add_message(conv_id, "assistant", msg, meta={"kind": "error"})
            return
        summary = extracted if len(extracted) <= 160 else extracted[:160] + "…"
        emit({"type": "tool_result", "name": "read_image", "summary": summary})
        emit({"type": "vision_meta", **vision_meta})
        pipeline_input = _merge_problem_text(content, extracted)
        prefix_log = [
            {"type": "tool_call", "name": "read_image",
             "label": "Reading problem from image(s)…" if en else "识别图片中的题目…"},
            {"type": "tool_result", "name": "read_image", "summary": summary},
        ]
        # 原始题图转 data URI 一并下传:建图/解答阶段直接看图,不只靠转写文本,
        # 避免电路图/几何图等"图里才有的信息"在纯文本流水线里丢失导致解答出错。
        data_uris = [d for d in (_img_to_data_uri(u) for u in images) if d]
        _pipeline_work(conv_id, pipeline_input, emit, uid, prefix_log=prefix_log,
                       images=data_uris, answer_lang=answer_lang)

    def _direct_solution_fallback(conv_id: str, content: str, emit, uid: str | None,
                                  tool_log: list, reason: str,
                                  images: list[str] | None = None,
                                  answer_lang: str | None = None):
        """建图阶段没有流式产出时,立刻降级为普通解答流,避免用户看到空白卡住。"""
        en = False if answer_lang == "zh" else ui_lang() == "en"
        client = LLMClient()
        label = ("Graph planning stalled; streaming a direct solution"
                 if en else "建图未开始流式输出，改为直接流式解答")
        emit({"type": "tool_result", "name": "generate_graph",
              "summary": ("Graph planning did not start streaming; using direct answer fallback."
                          if en else "建图阶段没有开始流式输出，已切换为直接解答。")})
        tool_log.append({"type": "tool_result", "name": "generate_graph",
                         "summary": ("Graph planning stalled; direct solution fallback."
                                     if en else "建图未开始流式输出，已切换为直接解答。")})
        emit({"type": "tool_call", "name": "compose_solution", "label": label})
        tool_log.append({"type": "tool_call", "name": "compose_solution", "label": label})
        parts: list[str] = []
        try:
            system = DIRECT_SOLUTION_SYSTEM_EN if en else DIRECT_SOLUTION_SYSTEM_ZH
            user = (f"Problem:\n{content}" if en else f"题目:\n{content}")
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": content_with_images(user, images)},
            ]
            with temporary_lang(answer_lang):
                for piece in client.chat_stream(
                        messages, heavy=True, temperature=0.25, max_tokens=7000):
                    parts.append(piece)
                    emit({"type": "token", "content": piece})
        except RunCancelled:
            if "".join(parts).strip():
                db.add_message(conv_id, "assistant", "".join(parts).strip(),
                               meta={"kind": "solution", "fallback": "direct"})
            raise
        except Exception as e:  # noqa: BLE001
            msg = (f"\n\n(Direct solution generation failed: {e})" if en
                   else f"\n\n(直接解答生成失败:{e})")
            parts.append(msg)
            emit({"type": "token", "content": msg})
        solution = "".join(parts).strip() or (
            "(failed to generate a solution)" if en else "(未能生成解答)")
        meta = {"tool_log": tool_log, "kind": "solution", "fallback": "direct",
                "fallback_reason": reason}
        db.add_message(conv_id, "assistant", solution, meta=meta)
        auth.record_usage(uid, "problem", _est_tokens(content), _est_tokens(solution), conv_id)
        if not solution.startswith("("):
            ex_id = library.attach_ai_solution(conv_id, solution)
            if ex_id:
                emit({"type": "library_solution_saved", "exercise_id": ex_id})
        done_summary = "Direct solution generated" if en else "直接解答已生成"
        emit({"type": "tool_result", "name": "compose_solution", "summary": done_summary})
        tool_log.append({"type": "tool_result", "name": "compose_solution",
                         "summary": done_summary})

    def _pipeline_work(conv_id: str, content: str, emit, uid: str | None = None,
                       prefix_log: list | None = None, images: list[str] | None = None,
                       answer_lang: str | None = None):
        tool_log = list(prefix_log or [])
        def _events():
            with temporary_lang(answer_lang):
                yield from run_pipeline(content, images=images)
        for ev in _events():
            # thinking 事件很多,不入库(否则撑爆 meta.tool_log);只记录结构性步骤
            if ev["type"] in ("tool_call", "tool_result", "pipeline_error"):
                tool_log.append({k: v for k, v in ev.items() if k != "graph"})
            if ev["type"] == "pipeline_done":
                graph_dict = ev["graph"]
                db.save_graph(conv_id, graph_dict)
                v = ev.get("validation", {})
                mode = ev.get("mode")
                en = ui_lang() == "en"
                if mode == "golden_demo":
                    mode_note = (
                        "\n\n> Currently in **demo mode** (no LLM configured); a built-in "
                        "reference graph is loaded. Add a relay API in Settings to generate "
                        "graphs and solutions for any problem."
                        if en else
                        "\n\n> 当前为 **demo 模式**(未配置 LLM),加载的是内置黄金参照图谱。"
                        "在设置中填入中转站 API 后可对任意证明题生成结构图与解答。"
                    )
                else:
                    mode_note = ""
                ok = v.get("ok")
                # 第一步:先产出"结构图"本身(右侧多视图据此渲染)
                if en:
                    status = "validated ✓" if ok else f"{len(v.get('errors', []))} to review"
                    head = (
                        f"**Structure graph generated: {graph_dict.get('title', '')}** — "
                        f"{len(graph_dict['nodes'])} nodes / {len(graph_dict['edges'])} edges / "
                        f"{status}.\nSee Graph / Nodes on the right (dev view also has Overview, "
                        f"Diagram, Objects, Trace). A layered solution is rebuilt below ↓"
                        f"{mode_note}"
                    )
                else:
                    head = (
                        f"**结构图已生成:{graph_dict.get('title', '')}** — "
                        f"{len(graph_dict['nodes'])} 节点 / {len(graph_dict['edges'])} 边 / "
                        f"{'校验通过 ✓' if ok else str(len(v.get('errors', []))) + ' 处待复核'}。\n"
                        "右侧可查看 图谱 / 节点(开发视图另含总览、图示、对象、追溯)。下面据此重建分层解答 ↓"
                        f"{mode_note}"
                    )
                db.add_message(
                    conv_id, "assistant", head,
                    meta={"graph_id": graph_dict["id"], "tool_log": tool_log, "kind": "structure"},
                )
                emit({
                    "type": "pipeline_done", "graph_id": graph_dict["id"],
                    "validation": v, "mode": mode, "summary": head,
                })

                # 第二步:据刚生成的结构图,流式重建完整、流畅的解答
                emit({"type": "tool_call", "name": "compose_solution",
                      "label": ("Rebuilding the full solution from the graph"
                                if ui_lang() == "en" else "据结构图重建完整解答")})
                parts: list[str] = []
                try:
                    graph_obj = ProofGraph.from_dict(graph_dict)
                    with temporary_lang(answer_lang):
                        for piece in synthesize_solution(graph_obj, images=images):
                            parts.append(piece)
                            emit({"type": "token", "content": piece})
                except RunCancelled:
                    # 用户终止:把已生成的部分落库,再向上抛由 run_manager 收尾。
                    if "".join(parts).strip():
                        db.add_message(conv_id, "assistant", "".join(parts).strip(),
                                       meta={"graph_id": graph_dict["id"], "kind": "solution"})
                    raise
                except Exception as e:  # noqa: BLE001 —— 解答失败不得中断流;给出可见反馈
                    msg = f"\n\n(解答生成出错:{e})"
                    parts.append(msg)
                    emit({"type": "token", "content": msg})
                solution = "".join(parts).strip() or (
                    "(failed to generate a solution)" if ui_lang() == "en" else "(未能生成解答)")
                db.add_message(conv_id, "assistant", solution,
                               meta={"graph_id": graph_dict["id"], "kind": "solution"})
                auth.record_usage(uid, "problem", _est_tokens(content),
                                  _est_tokens(solution), conv_id)
                # 若该会话由教材题解库"问 AI"发起,把解答回填为待复核的 AI 题解,
                # 并把证明图谱挂到题目上(题库共享,供题解页内联查看)。
                if not solution.startswith("("):
                    ex_id = library.attach_ai_solution(conv_id, solution)
                    library.attach_ai_graph(conv_id, graph_dict["id"])
                    if ex_id:
                        emit({"type": "library_solution_saved", "exercise_id": ex_id})
                emit({"type": "tool_result", "name": "compose_solution",
                      "summary": ("Full solution generated" if ui_lang() == "en"
                                  else "完整解答已生成")})
            elif ev["type"] == "pipeline_error":
                if ev.get("stage") == "generate":
                    if tool_log and tool_log[-1].get("type") == "pipeline_error":
                        tool_log.pop()
                    _direct_solution_fallback(
                        conv_id, content, emit, uid, tool_log,
                        ev.get("message", ""), images=images,
                        answer_lang=answer_lang,
                    )
                    return
                db.add_message(
                    conv_id,
                    "assistant",
                    f"流水线在 {ev['stage']} 阶段失败:{ev['message']}",
                    meta={"tool_log": tool_log},
                )
                emit(ev)
            else:
                emit(ev)

    def _chat_work(conv_id: str, content: str, emit, uid: str | None = None,
                   answer_lang: str | None = None):
        client = LLMClient()
        en = False if answer_lang == "zh" else ui_lang() == "en"
        sys_p = CHAT_SYSTEM + ("\n\nReply in English." if en else "\n\n用中文回答。")
        history = db.list_messages(conv_id)[-10:]
        s = get_settings()
        allow_images = bool(s.get("llm_base_url") and s.get("llm_api_key"))
        # 只给最近一条用户消息附带图片(历史每轮重传 base64 既费 token 又无必要)
        last_user_idx = max((i for i, m in enumerate(history) if m["role"] == "user"),
                            default=-1)
        has_imgs = allow_images and last_user_idx >= 0 and bool(
            (history[last_user_idx].get("meta") or {}).get("images"))
        if has_imgs:
            sys_p += ("\n\nThe user's latest message includes image(s); read them carefully "
                      "(they may contain a math problem, figure, handwriting or a screenshot) "
                      "and base your answer on what you see."
                      if en else
                      "\n\n用户最新消息附带了图片,请仔细识别图片内容(可能是题目、图形、手写或截图),"
                      "结合图片作答。")
        msgs = [{"role": "system", "content": sys_p}]
        for i, m in enumerate(history):
            imgs = (m.get("meta") or {}).get("images") or []
            if allow_images and i == last_user_idx and imgs:
                parts = []
                if m["content"]:
                    parts.append({"type": "text", "text": m["content"]})
                for u in imgs:
                    data_uri = _img_to_data_uri(u)
                    if data_uri:
                        parts.append({"type": "image_url",
                                      "image_url": {"url": data_uri}})
                msgs.append({"role": m["role"],
                             "content": parts or m["content"]})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        if not client.configured:
            reply = (
                "Currently in demo mode (no LLM configured). You can:\n"
                "1. Paste a **diagonal/multiplication operator spectrum** problem → built-in golden proof graph + MathScene;\n"
                "2. Paste a **Pythagorean theorem (area method)** problem → geometric area diagram + node details;\n"
                "3. Explore **Graph / Nodes** on the right (dev view also has Overview, Diagram, Objects, Trace).\n"
                "Add a relay base_url and api_key in Settings (bottom-left) to unlock full capability."
                if en else
                "当前为 demo 模式(未配置 LLM)。我可以:\n"
                "1. 粘贴一道**乘法/对角算子谱分类**题目 → 生成内置黄金证明图谱与 MathScene;\n"
                "2. 粘贴一道**勾股定理面积法**题目 → 生成几何面积图示与节点细节;\n"
                "3. 在右侧查看**图谱 / 节点**(开发视图另含总览、图示、对象、追溯)。\n"
                "在左下角设置中填入中转站 base_url 与 api_key 后解锁完整能力。"
            )
            db.add_message(conv_id, "assistant", reply)
            emit({"type": "token", "content": reply})
            auth.record_usage(uid, "chat", _est_tokens(content), _est_tokens(reply), conv_id)
            return
        full = []
        try:
            for piece in client.chat_stream(msgs):
                full.append(piece)
                emit({"type": "token", "content": piece})
        except (RuntimeError, LLMNotConfigured) as e:
            err = f"LLM 调用失败:{e}"
            full = [err]
            emit({"type": "token", "content": err})
        reply = "".join(full)
        db.add_message(conv_id, "assistant", reply)
        auth.record_usage(uid, "chat", _est_tokens(content), _est_tokens(reply), conv_id)

    # ------------------------------------------------------------- 图谱 / MathScene

    @app.get("/api/graphs/<graph_id>")
    def get_graph(graph_id):
        _graph_guard(graph_id)
        g = db.get_graph(graph_id)
        if not g:
            return jsonify({"error": "graph 不存在"}), 404
        graph = ProofGraph.from_dict(g)
        return jsonify({"graph": g, "depths": graph.topo_depths(), "validation": validate_all(graph)})

    @app.get("/api/graphs/<graph_id>/explain")
    def explain_graph(graph_id):
        _graph_guard(graph_id)
        g = db.get_graph(graph_id)
        if not g:
            return jsonify({"error": "graph 不存在"}), 404
        graph = ProofGraph.from_dict(g)
        scene = build_math_scene(graph)
        return jsonify({"scene": scene.to_dict(), "study": build_study_view(graph)})

    @app.get("/api/graphs/<graph_id>/trace/<node_id>")
    def trace(graph_id, node_id):
        _graph_guard(graph_id)
        g = db.get_graph(graph_id)
        if not g:
            return jsonify({"error": "graph 不存在"}), 404
        try:
            return jsonify(trace_node(ProofGraph.from_dict(g), node_id))
        except ValueError as e:
            return jsonify({"error": str(e)}), 404

    @app.post("/api/graphs/<graph_id>/nodes/<node_id>/debug")
    def debug(graph_id, node_id):
        _graph_guard(graph_id)
        g = db.get_graph(graph_id)
        if not g:
            return jsonify({"error": "graph 不存在"}), 404
        question = (request.json or {}).get("question", "").strip()
        if not question:
            return jsonify({"error": "question 不能为空"}), 400
        try:
            result = debug_node(ProofGraph.from_dict(g), node_id, question)
        except ValueError as e:
            return jsonify({"error": str(e)}), 404
        new_graph = result.pop("new_graph", None)
        if new_graph is not None:
            conv = db.graph_conv(graph_id)
            db.save_graph(conv, new_graph.to_dict())
            result["new_graph_id"] = new_graph.id
        conv = db.graph_conv(graph_id)
        if conv:
            db.add_message(
                conv,
                "assistant",
                f"**节点调试** `{node_id}`:{question}\n\n{result['answer']}",
                meta={"debug_node": node_id, "new_graph_id": result.get("new_graph_id")},
            )
        return jsonify(result)

    @app.post("/api/graphs/<graph_id>/patch")
    def patch_graph(graph_id):
        _graph_guard(graph_id)
        g = db.get_graph(graph_id)
        if not g:
            return jsonify({"error": "graph 不存在"}), 404
        patch = GraphPatch.from_dict(request.json or {})
        new_graph, invalidated = apply_patch(ProofGraph.from_dict(g), patch)
        report = validate_all(new_graph)
        conv = db.graph_conv(graph_id)
        db.save_graph(conv, new_graph.to_dict())
        return jsonify({"new_graph_id": new_graph.id, "invalidated": invalidated, "validation": report})

    # ------------------------------------------------------------- 解释层 / 旧动画入口

    @app.post("/api/graphs/<graph_id>/animate")
    def animate_removed(graph_id):
        # 动画功能已移除;保留 410 以便旧前端/旧客户端得到明确错误。
        if not db.get_graph(graph_id):
            return jsonify({"error": "graph 不存在"}), 404
        return jsonify({
            "error": "动画功能已移除。请使用 /api/graphs/<graph_id>/explain 获取 MathScene 完整图景。"
        }), 410

    # ------------------------------------------------------------- 设置

    @app.get("/api/settings")
    def get_settings_api():
        return jsonify(public_settings())

    @app.post("/api/settings")
    def post_settings():
        # 普通用户只能改界面语言;LLM/渲染等敏感配置走管理员后台。
        body = request.json or {}
        if g.user["role"] == "admin":
            patch = {k: v for k, v in body.items() if k in MUTABLE_KEYS}
        else:
            patch = {k: v for k, v in body.items() if k == "lang"}
        update_settings(patch)
        return jsonify(public_settings())

    return app
