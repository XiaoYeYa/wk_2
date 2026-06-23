"""Agent 式分步教案生成:把"一次性出稿"拆成多步,边想边产出,并通过 SSE 流式
把每一步的进度与思考过程推给前端展示。

四步(每步独立调用重模型,给 AI 更充分的思考时间):
1. 规划:分析主题与参考题目 → 确定要覆盖的知识点清单、题目↔教学环节的用法;
2. 知识点:为新/缺讲解的知识点逐条生成规范讲解;
3. 起草:按规划写出完整教案 Markdown(内联【知识点:名称】/【题目:ID】);
4. 规范化自检:对照清单复核并产出最终稿(教学目标须列全本课知识点及其要点、
   结构完整清晰、引用有效)。

事件协议(SSE,data: 每行一个 JSON):
- {"type":"step_start","key","title","index","total"}
- {"type":"thinking","content"}        # 归属当前步骤的流式文本
- {"type":"step_done","key","summary"}
- {"type":"lesson_done","result":{title,markdown,meta,created_knowledge_points,referenced_questions}}
- {"type":"lesson_error","message"}
"""
from __future__ import annotations

import re
from typing import Callable, Iterator

from app.core.llm_client import LLMClient, LLMNotConfigured, extract_json
from app.lesson_generation import (
    _candidate_questions, _ensure_h1, _existing_knowledge_points, _field,
    _persist_knowledge_points, _prune_question_refs, _strip_markdown_fence,
    _title_from_markdown, generate_lesson_draft, REF_KNOWLEDGE,
)
from app.storage import library as library_store

TOTAL_STEPS = 4

# 教案规范模板:draft / normalize 两步共用,确保产出统一、规范。
_TEMPLATE_ZH = (
    "教案必须包含并按此顺序组织(用二级标题):\n"
    "## 基本信息（学科、年级、课时、主题）\n"
    "## 教学目标（先用『### 本课知识点总览』小节，逐条列出本教案涉及的**全部**知识点："
    "每条形如『- 【知识点:名称】：一句话核心内容』；随后给出知识与技能、过程与方法、"
    "情感态度价值观三维目标）\n"
    "## 教学重点与难点\n## 教学准备\n## 教学过程（分环节、含时间分配；在合适处引用"
    "【题目:ID】作为例题/练习/检测，并自然嵌入【知识点:名称】）\n## 课堂检测\n"
    "## 分层支持\n## 板书设计\n## 作业设计\n## 教学反思（留白）\n"
    "数学公式用 $...$ 或 $$...$$。"
)
_TEMPLATE_EN = (
    "The lesson MUST contain these H2 sections in order:\n"
    "## Basic info\n## Objectives (start with a '### Knowledge-point overview' subsection "
    "listing EVERY knowledge point as '- 【知识点:NAME】: one-line core idea', then the "
    "three-dimensional objectives)\n## Key points & difficulties\n## Preparation\n"
    "## Procedure (timed segments; cite 【题目:ID】 as examples/exercises and embed "
    "【知识点:NAME】 where relevant)\n## Checks for understanding\n## Differentiated support\n"
    "## Board plan\n## Homework\n## Reflection (placeholder)\nUse $...$ or $$...$$ for math."
)


def _brief_exercise(ex: dict) -> dict:
    sol = ""
    for s in ex.get("solutions", []):
        if s.get("status") in ("published", "verified"):
            sol = (s.get("content") or "").strip()
            break
    return {
        "id": ex["id"], "exercise_no": ex.get("exercise_no") or "",
        "question": (ex.get("question") or "").strip()[:240], "tags": ex.get("tags", []),
        "status": ex.get("status"),
        "has_solution": ex.get("status") in ("verified", "published"),
        "solution": sol[:240],
    }


def _resolve_questions(payload: dict) -> tuple[list[dict], list[str]]:
    """合并用户显式选择的参考题目(优先)与按主题自动匹配的候选题目。"""
    chosen: list[dict] = []
    seen: set[str] = set()
    explicit: list[str] = []
    for raw in (payload.get("reference_exercise_ids") or [])[:20]:
        try:
            ex = library_store.get_exercise(str(raw))
        except Exception:
            ex = None
        if ex and ex["id"] not in seen:
            seen.add(ex["id"])
            explicit.append(ex["id"])
            chosen.append(_brief_exercise(ex))
    for q in _candidate_questions(payload):
        if q["id"] not in seen:
            seen.add(q["id"])
            chosen.append(q)
    return chosen, explicit


def _custom_questions(payload: dict) -> list[str]:
    """教师在框里手填的参考题(题库没有、无 ID)。支持数组或多行/空行分隔的文本。"""
    raw = payload.get("custom_questions")
    items: list[str] = []
    if isinstance(raw, list):
        items = [str(it).strip() for it in raw]
    elif isinstance(raw, str):
        blocks = re.split(r"\n\s*\n", raw.strip())   # 优先按空行分题
        if len(blocks) <= 1:
            blocks = raw.strip().split("\n")          # 退化为按行
        items = [b.strip() for b in blocks]
    out: list[str] = []
    for s in items:
        s = s[:600]
        if s and s not in out:
            out.append(s)
        if len(out) >= 12:
            break
    return out


def _custom_block(customs: list[str], lang: str) -> str:
    if not customs:
        return ""
    head = ("教师手填的参考题(题库中没有、无 ID):请把它们作为例题/练习/检测**完整写进教案正文**"
            "(原样保留题干,不要用【题目:ID】引用),并据此提炼并讲解相关知识点:" if lang != "en" else
            "Teacher-provided reference questions (not in the bank, no ID): write them out IN FULL "
            "in the lesson as examples/exercises (do NOT cite them via 【题目:ID】) and derive the "
            "relevant knowledge points from them:")
    return head + "\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(customs, 1))


def _questions_block(questions: list[dict], lang: str) -> str:
    if not questions:
        return ("题库候选题：（无可用题目，不要引用任何题目）" if lang != "en"
                else "Question candidates: (none — do not reference any question)")
    head = ("可引用题目（仅能用下列真实 ID，用【题目:ID】，不得编造）:" if lang != "en"
            else "Referenceable questions (use ONLY these real IDs via 【题目:ID】):")
    lines = [head]
    for q in questions:
        tag = "，".join(q.get("tags", []))
        sol = f"｜参考解答: {q['solution']}" if q.get("solution") else "｜（暂无解答）"
        lines.append(f"- ID={q['id']}｜题号 {q['exercise_no']}｜标签[{tag}]｜"
                     f"题干: {q['question']}{sol}")
    return "\n".join(lines)


def _kp_block(kps: list[dict], lang: str) -> str:
    if not kps:
        return "已有知识点：（无）" if lang != "en" else "Existing knowledge points: (none)"
    head = ("已有知识点(可用【知识点:名称】复用，名称须完全一致):" if lang != "en"
            else "Existing knowledge points (reuse via 【知识点:NAME】, exact name):")
    return head + "\n" + "\n".join(
        f"- {k['name']}（{'有讲解' if k.get('has_content') else '缺讲解'}）" for k in kps)


def _stream_step(llm: LLMClient, emit: Callable, system: str, user: str,
                 temperature: float, max_tokens: int) -> str:
    """流式调用模型,把每个 token 作为 thinking 事件推给前端,返回完整文本。"""
    buf: list[str] = []
    for piece in llm.chat_stream(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            heavy=True, temperature=temperature, max_tokens=max_tokens):
        if piece:
            buf.append(piece)
            emit({"type": "thinking", "content": piece})
    return "".join(buf)


def _meta(payload: dict, lang: str, title: str) -> dict:
    topic = _field(payload, "topic", 200)
    subject = _field(payload, "subject", 80)
    tags = [topic]
    if subject and subject.casefold() != topic.casefold():
        tags.append(subject)
    return {"title": title, "grade": _field(payload, "grade", 80), "tags": tags}


def stream_lesson_agent(payload: dict, lang: str = "zh",
                        client: LLMClient | None = None) -> Iterator[dict]:
    """分步生成教案,产出 SSE 事件(生成器)。最后产出 lesson_done 或 lesson_error。"""
    llm = client or LLMClient()
    if not llm.configured:
        yield {"type": "lesson_error",
               "message": ("管理员尚未配置 LLM，暂时无法生成教案" if lang != "en"
                           else "The administrator has not configured an LLM")}
        return

    topic = _field(payload, "topic", 200)
    if not topic:
        yield {"type": "lesson_error",
               "message": ("请填写教学主题" if lang != "en" else "Please enter a lesson topic")}
        return

    events: list[dict] = []
    emit = events.append  # 各步把事件塞进缓冲,本生成器统一 yield(保持顺序与背压)

    def drain() -> Iterator[dict]:
        while events:
            yield events.pop(0)

    try:
        questions, explicit = _resolve_questions(payload)
        customs = _custom_questions(payload)
        kps = _existing_knowledge_points()
        base = (f"教学主题：{topic}\n学科：{_field(payload,'subject',80) or '未指定'}\n"
                f"年级：{_field(payload,'grade',80) or '未指定'}\n"
                f"课时：{_field(payload,'duration',80) or '未指定'}\n"
                f"期望目标：{_field(payload,'objectives',2000) or '（由你拟定）'}\n"
                f"补充要求：{_field(payload,'requirements',3000) or '无'}\n\n"
                f"{_kp_block(kps, lang)}\n\n{_questions_block(questions, lang)}")
        if customs:
            base += "\n\n" + _custom_block(customs, lang)

        # ---------------------------------------------------- 步骤 1:规划
        emit({"type": "step_start", "key": "plan", "index": 1, "total": TOTAL_STEPS,
              "title": "规划教案结构与知识点" if lang != "en" else "Plan structure & knowledge points"})
        yield from drain()
        plan_sys = (
            "你是资深教学设计师,负责为一节课做教学规划。请先用简明中文写出你的分析思路"
            "(如何把主题拆成知识点、参考题目各自适合放在哪个教学环节),随后输出一个 ```json"
            " 代码块,结构为 {\"knowledge_points\":[{\"name\":字符串,\"is_new\":布尔,"
            "\"core\":一句话核心}], \"question_usage\":[{\"id\":字符串,\"usage\":用途简述}]}。"
            "knowledge_points 要覆盖讲清本主题所需的全部知识点(可包含已有知识点);"
            "question_usage 只能用给定的真实题目 ID。"
            if lang != "en" else
            "You are a senior instructional designer planning one lesson. First write concise "
            "reasoning, then output a ```json block: {\"knowledge_points\":[{\"name\",\"is_new\","
            "\"core\"}], \"question_usage\":[{\"id\",\"usage\"}]}. Cover all knowledge points "
            "needed; question ids must come from the given list.")
        plan_raw = _stream_step(llm, emit, plan_sys, base, 0.3, 2500)
        yield from drain()
        plan = {}
        try:
            parsed = extract_json(plan_raw)
            if isinstance(parsed, dict):
                plan = parsed
        except ValueError:
            plan = {}
        planned_kps = [str(k.get("name")).strip() for k in plan.get("knowledge_points", [])
                       if isinstance(k, dict) and k.get("name")]
        emit({"type": "step_done", "key": "plan",
              "summary": (f"规划 {len(planned_kps)} 个知识点 · 题库 {len(questions)} 题"
                          + (f" · 手填 {len(customs)} 题" if customs else "")
                          if lang != "en" else
                          f"{len(planned_kps)} knowledge points · {len(questions)} bank"
                          + (f" · {len(customs)} custom" if customs else ""))})
        yield from drain()

        # ---------------------------------------------------- 步骤 2:知识点讲解
        emit({"type": "step_start", "key": "kp", "index": 2, "total": TOTAL_STEPS,
              "title": "生成知识点讲解" if lang != "en" else "Write knowledge-point explanations"})
        yield from drain()
        existing_named = {k["name"]: k for k in kps}
        need = [n for n in planned_kps
                if not (existing_named.get(n) and existing_named[n].get("has_content"))]
        kp_defs: dict[str, str] = {}
        if need:
            kp_sys = (
                "你是学科专家。为下列知识点分别撰写规范、自洽的讲解(定义/定理陈述、核心公式、"
                "一个典型例子或证明思路、常见易错点)。先简述思路,再输出 ```json 代码块: "
                "{\"knowledge_points\":[{\"name\":字符串,\"content\":Markdown 讲解}]}。"
                "数学公式用 $...$。"
                if lang != "en" else
                "You are a subject expert. Write a clear self-contained explanation for each "
                "knowledge point (definition/theorem, key formula, an example or proof idea, "
                "common pitfalls). Brief reasoning, then a ```json block "
                "{\"knowledge_points\":[{\"name\",\"content\"}]}. Use $...$ for math.")
            kp_user = "需要讲解的知识点：\n" + "\n".join(f"- {n}" for n in need)
            kp_raw = _stream_step(llm, emit, kp_sys, kp_user, 0.3, 4000)
            yield from drain()
            try:
                parsed = extract_json(kp_raw)
                for item in (parsed.get("knowledge_points", []) if isinstance(parsed, dict) else []):
                    if isinstance(item, dict) and item.get("name"):
                        kp_defs[str(item["name"]).strip()] = str(item.get("content") or "")
            except ValueError:
                pass
        emit({"type": "step_done", "key": "kp",
              "summary": (f"新增/补全 {len(kp_defs)} 条讲解" if lang != "en"
                          else f"{len(kp_defs)} explanations")})
        yield from drain()

        # ---------------------------------------------------- 步骤 3:起草
        emit({"type": "step_start", "key": "draft", "index": 3, "total": TOTAL_STEPS,
              "title": "起草完整教案" if lang != "en" else "Draft the full lesson"})
        yield from drain()
        kp_overview = "\n".join(
            f"- {n}：{(kp_defs.get(n) or (existing_named.get(n,{}) or {}).get('preview') or '').strip()[:80]}"
            for n in planned_kps) or "（无）"
        draft_sys = (
            "你是经验丰富的一线教师。直接输出完整教案的 Markdown(不要代码围栏、不要解释、"
            "不要 JSON)。一个一级标题开头。" + _TEMPLATE_ZH +
            "正文中用【知识点:名称】引用知识点(名称须与下方清单完全一致),"
            "用【题目:ID】引用题目(只能用给定的真实 ID)。"
            if lang != "en" else
            "You are an experienced teacher. Output the full lesson Markdown only (no fences, "
            "no commentary, no JSON), starting with one H1. " + _TEMPLATE_EN +
            "Reference knowledge points as 【知识点:NAME】 (names must match the list) and "
            "questions as 【题目:ID】 (only the given real IDs).")
        draft_user = (base + "\n\n本课要覆盖的知识点(及要点):\n" + kp_overview +
                      "\n\n现在写出完整教案。")
        draft_md = _strip_markdown_fence(_stream_step(llm, emit, draft_sys, draft_user, 0.35, 7000))
        yield from drain()
        emit({"type": "step_done", "key": "draft",
              "summary": (f"初稿 {len(draft_md)} 字" if lang != "en" else f"draft {len(draft_md)} chars")})
        yield from drain()

        # ---------------------------------------------------- 步骤 4:规范化自检
        emit({"type": "step_start", "key": "review", "index": 4, "total": TOTAL_STEPS,
              "title": "规范化与自检" if lang != "en" else "Normalize & self-review"})
        yield from drain()
        review_sys = (
            "你是教学主管,负责把教案规范化定稿。检查并修正:(1)教学目标里必须有"
            "『本课知识点总览』,逐条列出正文用到的全部【知识点:名称】及一句话内容,无遗漏;"
            "(2)结构完整(基本信息/目标/重难点/准备/过程/检测/分层/板书/作业/反思)、表达清晰;"
            "(3)所有【题目:ID】只用给定真实 ID,删除编造引用;(4)保留并合理分布知识点与题目引用。"
            "直接输出修订后的完整教案 Markdown(不要代码围栏、不要解释、不要 JSON)。" + _TEMPLATE_ZH
            if lang != "en" else
            "You are the head teacher finalizing the lesson. Fix: (1) Objectives MUST include a "
            "knowledge-point overview listing every 【知识点:NAME】 used with a one-line idea; "
            "(2) complete, clear structure; (3) 【题目:ID】 only real given ids; (4) keep refs "
            "well distributed. Output the revised full Markdown only (no fences/JSON). " + _TEMPLATE_EN)
        review_user = ("可用题目 ID：" + ("、".join(q["id"] for q in questions) or "（无）") +
                       "\n\n待规范化的教案：\n" + draft_md)
        final_md = _strip_markdown_fence(_stream_step(llm, emit, review_sys, review_user, 0.25, 7000))
        if len(final_md) < max(200, len(draft_md) // 3):  # 自检异常退化则回退初稿
            final_md = draft_md

        # ---------------------------------------------------- 收尾:校验引用 + 落库
        title = _title_from_markdown(final_md, topic)
        final_md = _ensure_h1(final_md, title)
        allowed = {q["id"] for q in questions}
        final_md, used_q = _prune_question_refs(final_md, allowed)
        all_defs = dict(kp_defs)
        created = _persist_knowledge_points(final_md, all_defs)
        emit({"type": "step_done", "key": "review",
              "summary": (f"定稿 · 知识点 {len(set(REF_KNOWLEDGE.findall(final_md)))} · 引用 {len(used_q)} 题"
                          if lang != "en" else
                          f"final · {len(set(REF_KNOWLEDGE.findall(final_md)))} KP · {len(used_q)} questions")})
        yield from drain()
        yield {"type": "lesson_done", "result": {
            "title": title, "markdown": final_md, "content_type": "markdown",
            "meta": _meta(payload, lang, title),
            "created_knowledge_points": created, "referenced_questions": used_q}}
    except LLMNotConfigured as e:
        yield {"type": "lesson_error", "message": str(e)}
    except Exception as e:  # noqa: BLE001 —— 任意异常都尝试非流式兜底
        for ev in drain():
            yield ev
        try:
            res = generate_lesson_draft(payload, lang=lang, client=llm)
            yield {"type": "lesson_done", "result": res}
        except Exception:
            yield {"type": "lesson_error",
                   "message": (f"生成失败：{e}" if lang != "en" else f"Generation failed: {e}")}
