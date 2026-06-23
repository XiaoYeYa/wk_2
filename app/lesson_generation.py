"""AI lesson-plan draft generation.

The generator returns Markdown for preview. Persisting the draft remains an
explicit user action through the existing lesson-plan create endpoint.

为了让 AI 教案接入网站已有内容,生成时会:
- 把题库中与主题相关、且可用(优先有已发布/已验证解答)的题目作为候选喂给模型,
  允许它用 `【题目:题目ID】` 引用真实题目(只能用候选清单里的 ID,杜绝编造);
- 把已有知识点清单喂给模型,允许它用 `【知识点:名称】` 复用或新建知识点,并为新建
  的知识点给出讲解内容,生成后落库(只新增/补全空白,不覆盖已维护内容),
  这样阅读教案时点击知识点即可看到解释。
模型按结构化 JSON 输出;若中转站无法稳定产出 JSON,则降级为纯 Markdown(不含引用)。
"""
from __future__ import annotations

import re

from app.core.llm_client import LLMClient, LLMNotConfigured, extract_json
from app.storage import lessons as lessons_store
from app.storage import library as library_store

REF_QUESTION = re.compile(r"【题目[:：]\s*([A-Za-z0-9_\-]+)\s*】")
REF_KNOWLEDGE = re.compile(r"【知识点[:：]\s*([^】\n]{1,40}?)\s*】")

MAX_CANDIDATE_QUESTIONS = 10
MAX_EXISTING_KP = 40


def _field(payload: dict, name: str, limit: int) -> str:
    value = str(payload.get(name) or "").strip()
    return value[:limit]


def _strip_markdown_fence(text: str) -> str:
    value = (text or "").strip()
    match = re.fullmatch(r"```(?:markdown|md)?\s*([\s\S]*?)\s*```", value, re.I)
    if match:
        value = match.group(1).strip()
    return value


def _title_from_markdown(markdown: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+?)\s*$", markdown, re.M)
    return (match.group(1).strip() if match else fallback).strip()[:80]


def _keywords(payload: dict) -> list[str]:
    text = " ".join(_field(payload, n, 400) for n in ("topic", "subject", "objectives"))
    toks = re.split(r"[\s,，、；;。.\u3000/／()（）]+", text)
    out: list[str] = []
    for t in toks:
        t = t.strip()
        if len(t) >= 2 and t not in out:
            out.append(t)
    return out[:12]


def _candidate_questions(payload: dict) -> list[dict]:
    """挑选与主题相关、可被引用的题库题目(优先有解答的),供模型引用。"""
    try:
        tb = _field(payload, "textbook_id", 64)
        ch = _field(payload, "chapter_id", 64)
        rows = library_store.list_exercises(textbook_id=tb, chapter_id=ch)
        if not rows and tb:  # 指定教材内没有,放宽到全库
            rows = library_store.list_exercises()
        keywords = [k.lower() for k in _keywords(payload)]

        def score(ex: dict) -> int:
            hay = (ex.get("question", "") + " " + ex.get("exercise_no", "") + " "
                   + " ".join(ex.get("tags", []))).lower()
            return sum(1 for k in keywords if k in hay)

        scored = [(score(e), e) for e in rows]
        # 教材/章节已限定时即便关键词不命中也保留;否则只保留命中关键词的
        relevant = [e for s, e in scored if s > 0] if not (tb or ch) else \
            [e for _, e in sorted(scored, key=lambda x: -x[0])]
        # 有解答(verified/published)的排前面
        relevant.sort(key=lambda e: 0 if e.get("status") in ("verified", "published") else 1)

        out: list[dict] = []
        for e in relevant[:MAX_CANDIDATE_QUESTIONS]:
            full = library_store.get_exercise(e["id"]) or e
            sol = ""
            for s in full.get("solutions", []):
                if s.get("status") in ("published", "verified"):
                    sol = (s.get("content") or "").strip()
                    break
            out.append({
                "id": e["id"],
                "exercise_no": e.get("exercise_no") or "",
                "question": (e.get("question") or "").strip()[:240],
                "tags": e.get("tags", []),
                "status": e.get("status"),
                "has_solution": e.get("status") in ("verified", "published"),
                "solution": sol[:240],
            })
        return out
    except Exception:
        return []


def _existing_knowledge_points() -> list[dict]:
    try:
        return lessons_store.list_knowledge_points()[:MAX_EXISTING_KP]
    except Exception:
        return []


def _context_block(questions: list[dict], kps: list[dict], lang: str) -> str:
    lines: list[str] = []
    if kps:
        lines.append("已有知识点(可用【知识点:名称】复用，名称须完全一致):"
                     if lang != "en" else
                     "Existing knowledge points (reuse with 【知识点:NAME】, exact name):")
        for k in kps:
            flag = "有讲解" if k.get("has_content") else "缺讲解"
            lines.append(f"- {k['name']}（{flag}）")
    else:
        lines.append("已有知识点：（无）" if lang != "en" else "Existing knowledge points: (none)")
    lines.append("")
    if questions:
        lines.append("题库候选题（仅能用下列真实 ID 引用，用【题目:ID】，不得编造 ID）:"
                     if lang != "en" else
                     "Question bank candidates (reference ONLY these real IDs via 【题目:ID】):")
        for q in questions:
            tag = "，".join(q.get("tags", []))
            sol = f"｜参考解答: {q['solution']}" if q.get("solution") else "｜（暂无解答）"
            lines.append(
                f"- ID={q['id']}｜题号 {q['exercise_no']}｜标签[{tag}]｜"
                f"题干: {q['question']}{sol}")
    else:
        lines.append("题库候选题：（无可用题目，本次不要引用任何题目）"
                     if lang != "en" else
                     "Question bank candidates: (none — do not reference any question)")
    return "\n".join(lines)


def build_lesson_prompt(payload: dict, lang: str = "zh",
                        questions: list[dict] | None = None,
                        kps: list[dict] | None = None) -> tuple[str, str, dict]:
    topic = _field(payload, "topic", 200)
    if not topic:
        raise ValueError("请填写教学主题" if lang != "en" else "Please enter a lesson topic")

    subject = _field(payload, "subject", 80)
    grade = _field(payload, "grade", 80)
    duration = _field(payload, "duration", 80)
    objectives = _field(payload, "objectives", 2000)
    requirements = _field(payload, "requirements", 3000)
    context = _context_block(questions or [], kps or [], lang)

    if lang == "en":
        system = (
            "You are an experienced teacher and instructional designer. Create a practical, "
            "classroom-ready lesson plan that integrates the site's own resources. "
            "Return STRICT JSON only (no markdown fences, no commentary) with this shape: "
            '{\"title\": str, \"markdown\": str, \"knowledge_points\": '
            '[{\"name\": str, \"content\": str}]}. '
            "The 'markdown' is the full lesson plan: one H1 title, clear H2/H3 sections, "
            "covering basic info, objectives, key/difficult points, preparation, a timed "
            "procedure, checks for understanding, differentiated support, board plan, homework "
            "and a reflection placeholder. Use $...$ or $$...$$ for math. "
            "Reference knowledge points inline as 【知识点:NAME】 — reuse an existing name "
            "verbatim when suitable, otherwise introduce a new one. For every NEW knowledge "
            "point you reference, add an entry to 'knowledge_points' with a clear, self-contained "
            "explanation (definition/theorem, key formula, a worked example or proof idea, common "
            "pitfalls). Reference exercises inline as 【题目:ID】 using ONLY the candidate IDs "
            "given below; never invent IDs, and reference a question only where pedagogically "
            "relevant. If no candidates are provided, do not reference any question."
        )
        user = (
            f"Topic: {topic}\nSubject: {subject or 'Not specified'}\n"
            f"Grade / learner level: {grade or 'Not specified'}\n"
            f"Duration: {duration or 'Not specified'}\n"
            f"Requested objectives: {objectives or 'Infer suitable objectives from the topic.'}\n"
            f"Additional requirements: {requirements or 'None'}\n\n"
            f"--- Site resources ---\n{context}\n\n"
            "Write the complete lesson plan now as the JSON described above."
        )
    else:
        system = (
            "你是一名经验丰富的一线教师和教学设计师。请生成可直接修改使用、并充分利用本站"
            "已有资源的教案。只输出严格 JSON（不要代码围栏，不要任何解释），结构为："
            '{"title": 字符串, "markdown": 字符串, "knowledge_points": '
            '[{"name": 字符串, "content": 字符串}]}。'
            "其中 markdown 是完整教案：一个一级标题，清晰的二、三级标题，包含基本信息、"
            "教学目标、重点与难点、教学准备、带时间分配的教学过程、课堂检测、分层支持、"
            "板书设计、作业设计、教学反思留白。数学公式用 $...$ 或 $$...$$。"
            "在正文中用【知识点:名称】引用知识点：能复用下方已有知识点时名称必须完全一致；"
            "否则可新建。对你引用的每一个【新】知识点，都要在 knowledge_points 里给出一条"
            "清晰、自洽的讲解（定义/定理陈述、核心公式、一个典型例题或证明思路、常见易错点）。"
            "在正文中用【题目:ID】引用题目，且只能使用下方候选清单中的真实 ID，严禁编造 ID；"
            "仅在教学上合适处引用。若没有候选题目，则不要引用任何题目。"
        )
        user = (
            f"教学主题：{topic}\n学科：{subject or '未指定'}\n"
            f"年级或学习阶段：{grade or '未指定'}\n课时长度：{duration or '未指定'}\n"
            f"期望教学目标：{objectives or '请根据主题合理拟定'}\n"
            f"补充要求：{requirements or '无'}\n\n"
            f"--- 本站可用资源 ---\n{context}\n\n"
            "现在按上述 JSON 结构生成完整教案。内容应具体、可执行，并保留教师二次编辑空间。"
        )

    meta = {"topic": topic, "subject": subject, "grade": grade, "duration": duration}
    return system, user, meta


def _ensure_h1(markdown: str, title: str) -> str:
    if not re.search(r"^#\s+", markdown, re.M):
        return f"# {title}\n\n{markdown}"
    return markdown


def _prune_question_refs(markdown: str, allowed_ids: set[str]) -> tuple[str, list[str]]:
    """删除引用了不存在 ID 的题目标记,避免阅读时出现"失效引用"。返回(清理后, 有效ID)。"""
    used: list[str] = []

    def repl(m: re.Match) -> str:
        ex_id = m.group(1)
        if ex_id in allowed_ids:
            if ex_id not in used:
                used.append(ex_id)
            return m.group(0)
        return ""  # 丢弃编造的引用
    return REF_QUESTION.sub(repl, markdown), used


def _persist_knowledge_points(markdown: str, kp_defs: dict[str, str]) -> list[str]:
    """为正文引用到的知识点落库:不存在或内容为空时创建/补全,已维护过的不覆盖。"""
    created: list[str] = []
    for name in dict.fromkeys(REF_KNOWLEDGE.findall(markdown)):
        name = name.strip()
        if not name:
            continue
        try:
            existing = lessons_store.get_kp_by_name(name)
            if existing and (existing.get("content") or "").strip():
                continue  # 已有讲解,尊重人工维护
            content = (kp_defs.get(name) or "").strip()
            if existing is None or content:
                lessons_store.upsert_knowledge_point(name, content)
                created.append(name)
        except Exception:
            continue
    return created


def generate_lesson_draft(payload: dict, lang: str = "zh",
                          client: LLMClient | None = None) -> dict:
    llm = client or LLMClient()
    if not llm.configured:
        raise LLMNotConfigured(
            "管理员尚未配置 LLM，暂时无法生成教案"
            if lang != "en" else
            "The administrator has not configured an LLM"
        )

    questions = _candidate_questions(payload)
    kps = _existing_knowledge_points()
    system, user, request_meta = build_lesson_prompt(payload, lang, questions, kps)
    fallback_title = request_meta["topic"]

    raw = llm.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        heavy=True, temperature=0.3, max_tokens=7000,
    )

    data: dict | None = None
    try:
        parsed = extract_json(raw)
        if isinstance(parsed, dict) and str(parsed.get("markdown") or "").strip():
            data = parsed
    except ValueError:
        data = None

    created_kps: list[str] = []
    used_questions: list[str] = []
    if data is not None:
        markdown = str(data.get("markdown") or "").strip()
        title = (str(data.get("title") or "").strip()
                 or _title_from_markdown(markdown, fallback_title))[:80]
        markdown = _ensure_h1(markdown, title)
        allowed = {q["id"] for q in questions}
        markdown, used_questions = _prune_question_refs(markdown, allowed)
        kp_defs = {}
        for item in (data.get("knowledge_points") or []):
            if isinstance(item, dict) and item.get("name"):
                kp_defs[str(item["name"]).strip()] = str(item.get("content") or "")
        created_kps = _persist_knowledge_points(markdown, kp_defs)
    else:
        # 降级:把回复当作纯 Markdown 使用(不含引用)
        markdown = _strip_markdown_fence(raw)
        if not markdown:
            raise RuntimeError(
                "AI 未返回教案内容" if lang != "en" else "The AI returned an empty lesson plan"
            )
        title = _title_from_markdown(markdown, fallback_title)
        markdown = _ensure_h1(markdown, title)

    tags = [request_meta["topic"]]
    if (request_meta["subject"]
            and request_meta["subject"].casefold() != request_meta["topic"].casefold()):
        tags.append(request_meta["subject"])
    return {
        "title": title,
        "markdown": markdown,
        "content_type": "markdown",
        "meta": {"title": title, "grade": request_meta["grade"], "tags": tags},
        "created_knowledge_points": created_kps,
        "referenced_questions": used_questions,
    }
