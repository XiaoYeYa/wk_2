"""Pipeline:Problem Text → ProblemSpec → ProofGraph → Checked。

设计要点:
- 每个阶段独立 LLM 调用、独立可重试;LLM 不可用时回退 demo 模式(黄金图谱)。
- LLM 只做"识别模式 + 填充模板槽位",骨架/上下文/符号来自 pattern 模板。
- run_pipeline 是生成器,产出工具调用风格的事件流(SSE 直接转发)。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.core.config import lang as _ui_lang
from app.core.config import get_settings, is_gemini_model
from app.core.llm_client import (LLMClient, LLMNotConfigured, content_with_images,
                                 extract_json)


def _lang_directive() -> str:
    """追加到 LLM 提示词,强制输出语言;英文模式下所有自然语言字段必须英文。"""
    if _ui_lang() == "en":
        return ("\n\nLANGUAGE: Write ALL natural-language text in ENGLISH only "
                "(titles, descriptions, justifications, explanations, names, prose). "
                "Keep LaTeX as-is and WRAP every math symbol/expression in inline $...$ "
                "inside titles and natural-language fields (e.g. write '$\\mathscr{H}$ is a Hilbert space', "
                "'Compute $\\|Px\\|^2$' — never degrade math symbols to plain letters). "
                "Use step headings like '### Step k · <layer name>' and refer to nodes as 'node N'.")
    return ("\n\n语言:所有自然语言文字(标题、描述、理由、说明、正文)一律用中文,"
            "其中出现的数学符号/表达式必须用行内 $...$ 包裹(如「$\\mathscr{H}$ 是 Hilbert 空间」「计算 $\\|Px\\|^2$」,"
            "不要降级成纯文本字母),节点引用写作「节点N」。")
from app.ir import (EDGE_RELATIONS, GraphPatch, ProblemSpec, ProofContext,
                    ProofEdge, ProofGraph, ProofNode, Symbol, apply_patch, new_id)
from app.registry import get_registry
from app.validators import validate_all


def _vision_heavy_flag(images: list[str] | None) -> bool:
    """有图片时给建图/解答 LLM 调用挑选支持视觉的模型位。

    无图片:维持 heavy=True(强模型)。
    有图片:heavy 模型本身支持视觉(Gemini)就继续用 heavy(更强);否则退到
    light(多模态识图已要求 light 为 Gemini),确保生成模型真的"看得到"图。
    """
    if not images:
        return True
    return is_gemini_model(get_settings().get("llm_model_heavy"))

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "registry" / "data" / "golden"
GOLDEN_BY_PATTERN = {
    "diagonal_operator_spectral_classification": GOLDEN_DIR / "diagonal_operator_graph.json",
    "pythagorean_area_proof": GOLDEN_DIR / "pythagorean_area_graph.json",
    # 旧版 pattern id(已并入面积法):历史会话里的图谱仍可能携带它
    "pythagorean_theorem": GOLDEN_DIR / "pythagorean_area_graph.json",
}


# ================================================================ Layer 1: parse

PARSE_SYSTEM = """你是数学问题解析器。给定一道数学题,完成:
1. 在给出的 pattern 列表中选择最匹配的 pattern_id(都不匹配则 null);
2. 抽取核心数学对象与目标;
3. 把用户记号对齐到模板符号(notation_map: 用户写法 -> 模板符号id)。
输出 JSON: {"pattern_id": str|null, "pattern_confidence": 0~1, "domain": str,
"objects": [{"name","latex","kind"}], "goals": [{"description","latex"}],
"assumptions": [str], "notation_map": {str: str}}"""


def parse_problem(raw_input: str, images: list[str] | None = None) -> ProblemSpec:
    reg = get_registry()
    spec = ProblemSpec(id=new_id("problem"), raw_input=raw_input)
    kw_pattern, kw_score = reg.match_pattern(raw_input)

    client = LLMClient()
    if client.configured:
        try:
            pat_briefs = [{"id": p["id"], "name": p["name"],
                           "keywords": p["keywords"][:8],
                           "template_symbols": [s["id"] for s in p["template_symbols"]]}
                          for p in reg.patterns.values()]
            data = client.complete_json(
                PARSE_SYSTEM,
                f"可用 patterns:\n{json.dumps(pat_briefs, ensure_ascii=False)}\n\n题目:\n{raw_input}",
                heavy=False, max_tokens=2000, images=images)
            spec = ProblemSpec.from_dict({**data, "id": spec.id, "raw_input": raw_input})
            # 交叉验证:LLM 给出的 pattern 必须真实存在,否则退回关键词匹配
            if spec.pattern_id and not reg.pattern(spec.pattern_id):
                spec.pattern_id = kw_pattern or ""
        except (ValueError, RuntimeError, LLMNotConfigured):
            pass
    if not spec.pattern_id:
        spec.pattern_id = kw_pattern or ""
        spec.pattern_confidence = kw_score
        spec.domain = spec.domain or (reg.pattern(spec.pattern_id) or {}).get("domain", "")
    return spec


# ================================================================ Layer 2: generate

def load_golden_graph(pattern_id: str | None = None) -> ProofGraph:
    path = GOLDEN_BY_PATTERN.get(pattern_id or "", GOLDEN_BY_PATTERN["diagonal_operator_spectral_classification"])
    g = ProofGraph.from_dict(json.loads(path.read_text(encoding="utf-8")))
    g.id = new_id("graph")
    return g


def _emit_graph_plan_steps(graph: ProofGraph):
    """Turn an already-built graph into visible planning steps for demo/static paths."""
    depths = graph.topo_depths()
    ordered = sorted(graph.nodes, key=lambda n: (depths.get(n.id, 0),
                                                 0 if n.node_type == "goal" else 1,
                                                 n.id))
    idx = 0
    for n in ordered:
        if n.node_type == "goal":
            continue
        idx += 1
        yield ("step", {
            "index": idx,
            "id": n.id,
            "type": n.node_type,
            "title": n.title,
            "natural": n.statement_natural,
            "latex": n.statement_latex,
        })


def _pattern_hint(reg, pat) -> str:
    """把命中的 pattern 知识(已知基础、易错点)注入开放域规划 prompt,
    让模型"先想后拆"时利用模板沉淀,但不再要求它直接输出受严格枚举约束的图。"""
    if not pat:
        return ""
    foundations = [{"id": it["id"], "name": it["name"],
                    "statement_latex": it["statement_latex"]}
                   for it in reg.foundations_for_pattern(pat["id"])]
    return (
        f"\n\n本题命中已知题型「{pat['name']}」,可参考以下沉淀知识(foundations 可直接"
        f"沿用这些 id):\n已知基础:\n{json.dumps(foundations, ensure_ascii=False)}\n"
        f"已知易错点(写进相关 step 的 pitfalls):\n"
        f"{json.dumps(pat.get('common_pitfalls', []), ensure_ascii=False)}")


def iter_generate_graph(spec: ProblemSpec, max_attempts: int = 3,
                        images: list[str] | None = None):
    """生成器版建图:yield ('thinking'|'step', payload)…,最后 yield ('result', (graph, report, mode))。

    LLM 可用时统一走"规划 → 确定性组装"路径:模型只产出证明结构计划,
    节点类型/边关系/枚举/无环性由 _plan_to_graph 掌控,产物天然通过结构校验,
    彻底消除了旧版"生成完整 ProofGraph → 校验失败 → 反复重试"的循环。
    mode: llm_open | golden_demo。
    """
    reg = get_registry()
    pat = reg.pattern(spec.pattern_id)
    client = LLMClient()

    if client.configured:
        yield from iter_generate_graph_open(spec, pattern_hint=_pattern_hint(reg, pat),
                                            images=images)
        return

    if pat is None:
        if _ui_lang() == "en":
            supported = ", ".join(p["name"] for p in reg.patterns.values())
            raise ValueError(
                "Could not recognize the problem pattern. Running in demo mode (LLM not configured); "
                "built-in support: " + supported +
                ". Configure an LLM to generate graphs for arbitrary proofs, or add a pattern in the Registry.")
        supported = "、".join(p["name"] for p in reg.patterns.values())
        raise ValueError(
            "未能识别问题模式。当前为 demo 模式(未配置 LLM),内置支持: " + supported +
            "。配置 LLM 后可对任意证明题生成结构图,或在 Registry 中新增 pattern。")

    graph = load_golden_graph(spec.pattern_id)
    graph.problem_id = spec.id
    graph.pattern_id = spec.pattern_id or graph.pattern_id
    graph.change_summary = "demo 模式:LLM 未配置,加载对应黄金参照图谱"
    if _ui_lang() == "en":
        yield ("thinking", "LLM is not configured; replaying the built-in proof graph as a visible plan.\n")
    else:
        yield ("thinking", "当前未配置 LLM；正在把内置证明图谱展开为可见的分步规划。\n")
    yield from _emit_graph_plan_steps(graph)
    yield ("result", (graph, validate_all(graph), "golden_demo"))


def generate_graph(spec: ProblemSpec, max_attempts: int = 3) -> tuple[ProofGraph, dict, str]:
    """非流式封装:返回 (graph, validation_report, mode)。"""
    result = None
    for kind, payload in iter_generate_graph(spec, max_attempts):
        if kind == "result":
            result = payload
    if result is None:
        raise ValueError("结构图生成未产出结果。")
    return result


# ====================================================== Layer 2b: 开放域通用证明

OPEN_PLAN_SYSTEM = """你是数学证明的结构规划器。给定任意一道证明题/求解题,先在脑中完成证明,
再把它拆成一个"证明结构计划"(供下游确定性地组装成证明图谱)。

要求:
1. 只输出一个合法 JSON,不要 markdown 围栏,不要解释。
2. **逐句精读题面,先拆条件与目标**:
   - 题目给出的每个已知条件单独列为 conditions 的一项(每个数值、关系、约束各自一条,
     禁止把多个条件合并成一条);
   - 题目每一问 / 每个待证结论单独列为 goals 的一项(如「(1)…(2)…」就是两个 goal)。
3. 把解答/证明拆成有序的 steps;每个 step 是"一条可被引用或验证的数学断言",主干优先,
   琐碎代数并入该步的 natural/justification。
4. 显式声明本题用到的全部基础(定义/公理/已知定理/原理)放进 foundations,
   每个给一个稳定 id(形如 DEF-..., AX-..., THM-..., LEM-..., PRIN-...)。
5. step 的引用规则:
   - uses_conditions 只能引用 conditions 里的 id;每个条件至少被一个 step 使用;
   - uses_foundations 只能引用 foundations 里声明过的 id;
   - depends_on 只能引用更靠前的 step id(保持有向无环)。
6. 每个 goal 至少被一个 type=conclusion 的 step 通过 serves_goals 指向;
   有几问就应有几个 conclusion step,分别收束对应的那一问。
7. **数学符号一律用行内 LaTeX**:title / natural / justification 等所有自然语言字段中,
   只要出现数学符号、变量或表达式,都必须用行内 $...$ 包裹,以便正确渲染。
   例如标题写「$\\mathscr{H}$ 是一个 Hilbert 空间」「计算 $\\|Px\\|^2$」,
   而不是「H 是一个 Hilbert 空间」「Compute ||Px||^2」。绝不要把数学符号降级成纯文本字母。

输出 JSON 结构:
{
 "is_provable": true,
 "title": "简短标题(含数学符号时用 $...$,如 $\\mathscr{H}$ 上的投影算子)",
 "domain": "如 number_theory / real_analysis / geometry / algebra ...",
 "conditions": [{"id":"cond_1", "natural":"一条已知条件,数学符号用 $...$ 包裹(如 $\\mathscr{H}$ 是 Hilbert 空间)", "latex":"对应 LaTeX(可空)"}],
 "goals": [{"id":"goal_1", "natural":"这一问要求解/证明什么(数学符号用 $...$)", "latex":"目标的 LaTeX"}],
 "objects": [{"id","symbol(LaTeX)","name","kind","role","definition","introduced_by(step id, 可空)"}],
 "foundations": [{"id","kind","name","statement_latex","explanation"}],
 "steps": [
   {"id":"slug", "type":"setup|definition|construction|lemma|calculation|case|condition_check|conclusion",
    "title":"短标题(数学符号用 $...$,如 计算 $\\|Px\\|^2$)", "natural":"这一步在做什么/得到什么,数学符号用 $...$ 包裹", "latex":"核心断言的 LaTeX",
    "depends_on":["更靠前的 step id"], "uses_conditions":["cond_1"],
    "uses_foundations":["foundation id"], "serves_goals":["goal_1(仅 conclusion step 填)"],
    "justification":"为什么这一步成立(引用依赖与基础)", "pitfalls":["可选的易错点"]}
 ]
}
若输入不是一个可证明/可求解的数学命题,则输出 {"is_provable": false, "reason": "原因"}。"""


_OPEN_NODE_TYPE = {
    "setup": "setup", "definition": "definition", "construction": "construction",
    "lemma": "lemma", "calculation": "calculation", "case": "case",
    "case_split": "case_split", "condition_check": "condition_check",
    "conclusion": "conclusion", "goal": "goal", "object": "object",
    "theorem_invocation": "theorem_invocation", "remark": "remark", "example": "example",
}
_OPEN_CLAIM_TYPE = {
    "goal": "proof_goal", "setup": "instantiation", "definition": "construction",
    "construction": "construction", "lemma": "implication", "calculation": "computation",
    "case": "case_cover", "case_split": "case_cover", "condition_check": "condition_check",
    "conclusion": "proof_goal",
}
_OPEN_SOURCE_LEVEL = {
    "goal": "conclusion", "setup": "definition", "definition": "definition",
    "construction": "definition", "lemma": "derived_lemma", "calculation": "calculation",
    "case": "calculation", "case_split": "calculation", "condition_check": "calculation",
    "conclusion": "conclusion",
}


def _slug(raw: str, used: set[str], fallback: str = "step") -> str:
    s = re.sub(r"[^0-9a-zA-Z_]+", "_", str(raw or "")).strip("_").lower()
    if not s:
        s = new_id(fallback)
    base, i = s, 2
    while s in used:
        s = f"{base}_{i}"
        i += 1
    used.add(s)
    return s


def _rel_for(target_type: str) -> str:
    rel = {"conclusion": "concludes", "calculation": "computes", "lemma": "uses_lemma",
           "construction": "constructs", "definition": "uses_definition",
           "case": "case_of", "condition_check": "verifies_condition"}.get(target_type, "uses_lemma")
    return rel if rel in EDGE_RELATIONS else "uses_lemma"


def _plan_to_graph(spec: ProblemSpec, plan: dict) -> ProofGraph:
    """把 LLM 的"证明结构计划"确定性地组装成一个合法 ProofGraph。

    由本函数掌控节点类型/边关系/枚举/无环性,因此产物默认就能通过结构校验 ——
    这是开放域稳定性的关键:不要求 LLM 直接吐出受严格枚举约束的 ProofGraph。
    """
    used_ids: set[str] = set()

    # ---- foundations(本题声明的基础)→ graph.local_foundations
    foundations = []
    found_ids: set[str] = set()
    for f in plan.get("foundations", []) or []:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or "").strip() or _slug(f.get("name") or "DEF", used_ids, "DEF")
        if fid in found_ids:                       # 同一 id 重复声明 → 去重
            fid = _slug(fid, used_ids, "DEF")
        found_ids.add(fid)
        used_ids.add(fid)                          # 预占,避免 step/object slug 撞车
        foundations.append({
            "id": fid, "kind": f.get("kind", "definition"),
            "name": f.get("name", fid), "statement_latex": f.get("statement_latex", ""),
            "explanation": f.get("explanation", ""),
        })

    # ---- objects → symbols(供对象表 / 通用图示)
    symbols, intro_map = [], {}
    for o in plan.get("objects", []) or []:
        if not isinstance(o, dict):
            continue
        oid = _slug(o.get("id") or o.get("symbol") or o.get("name") or "obj", used_ids, "obj")
        intro_map[oid] = o.get("introduced_by")
        symbols.append(Symbol(
            id=oid, latex=o.get("symbol", "") or o.get("latex", ""),
            name=o.get("name", oid), role=o.get("role", "") or o.get("kind", ""),
            definition_node_id=None, aliases=[],
        ))

    # ---- 条件节点(题面逐条拆开的已知条件;无依赖 → 落在图谱顶层)
    _en = _ui_lang() == "en"
    cond_specs = [c for c in (plan.get("conditions") or []) if isinstance(c, dict)]
    cond_map: dict[str, str] = {}
    cond_nodes: list[ProofNode] = []
    for idx, c in enumerate(cond_specs):
        raw = c.get("id") or f"cond_{idx + 1}"
        cid = _slug(raw, used_ids, "cond")
        cond_map[str(raw)] = cid
        _cond_default = f"Condition {idx + 1}" if _en else f"条件 {idx + 1}"
        cond_nodes.append(ProofNode(
            id=cid, context_id="ctx_root", node_type="setup",
            title=(c.get("title") or c.get("natural") or _cond_default)[:80],
            statement_latex=c.get("latex", ""),
            statement_natural=c.get("natural", ""),
            statement_canonical={"claim_type": "instantiation"},
            source_level="definition", validation_status="valid",
            generated_by="llm_open",
            explanation="Given condition stated in the problem." if _en else "题目给出的已知条件。",
        ))

    # ---- 目标节点(每一问一个;只接收 concludes 入边 → 落在图谱最底层)
    goal_specs = [g for g in (plan.get("goals") or []) if isinstance(g, dict)]
    if not goal_specs:                          # 兼容旧版单 goal 计划
        g0 = plan.get("goal") or {}
        goal_specs = [{"id": "goal", "natural": g0.get("natural", ""),
                       "latex": g0.get("latex", "")}]
    goal_anchor = [foundations[0]["id"]] if foundations else []
    goal_map: dict[str, str] = {}
    goal_nodes: list[ProofNode] = []
    for idx, g in enumerate(goal_specs):
        raw = g.get("id") or f"goal_{idx + 1}"
        gid = _slug(raw, used_ids, "goal")
        goal_map[str(raw)] = gid
        if _en:
            _goal_default = "Goal" if len(goal_specs) == 1 else f"Goal {idx + 1}"
        else:
            _goal_default = "目标" if len(goal_specs) == 1 else f"目标 {idx + 1}"
        goal_nodes.append(ProofNode(
            id=gid, context_id="ctx_root", node_type="goal",
            title=(g.get("title") or _goal_default)[:80],
            statement_latex=g.get("latex", ""), statement_natural=g.get("natural", ""),
            statement_canonical={"claim_type": "proof_goal"},
            source_level="conclusion", foundation_anchor_ids=list(goal_anchor),
            validation_status="valid", generated_by="llm_open",
            explanation="The objective the problem asks to solve / prove." if _en else "本题要求解/证明的目标。",
        ))
    nodes: list[ProofNode] = [*cond_nodes, *goal_nodes]

    # ---- step 节点(记录原始 id → 最终 id,且 step 只能依赖更靠前的 step)
    step_specs = [s for s in (plan.get("steps") or []) if isinstance(s, dict)]
    id_map: dict[str, str] = {}
    order_index: dict[str, int] = {}
    step_nodes = []
    for idx, s in enumerate(step_specs):
        raw_id = s.get("id") or f"step_{idx+1}"
        nid = _slug(raw_id, used_ids, "step")
        id_map[str(raw_id)] = nid
        order_index[nid] = idx
        ntype = _OPEN_NODE_TYPE.get(s.get("type", ""), "calculation")
        refs = [fid for fid in (s.get("uses_foundations") or []) if fid in found_ids]
        node = ProofNode(
            id=nid, context_id="ctx_root", node_type=ntype,
            title=(s.get("title") or s.get("natural") or nid)[:80],
            statement_latex=s.get("latex", ""),
            statement_natural=s.get("natural", ""),
            statement_canonical={"claim_type": _OPEN_CLAIM_TYPE.get(s.get("type", ""), "computation")},
            symbols_used=[], local_assumptions=[],
            source_refs=list(refs), source_level=_OPEN_SOURCE_LEVEL.get(s.get("type", ""), "calculation"),
            foundation_anchor_ids=list(refs),
            validation_status="valid", generated_by="llm_open",
            explanation=s.get("justification", ""),
            pitfalls=[p for p in (s.get("pitfalls") or []) if isinstance(p, str)],
        )
        step_nodes.append(node)
        nodes.append(node)

    # symbols 的引入节点回填
    for sym in symbols:
        intro = intro_map.get(sym.id)
        if intro and str(intro) in id_map:
            sym.definition_node_id = id_map[str(intro)]

    # ---- 边:depends_on(只连更靠前的 step,保证无环)
    edges: list[ProofEdge] = []
    seen_edge: set[tuple] = set()

    def _add_edge(src: str, dst: str, relation: str, why: str = ""):
        key = (src, dst)
        if src and dst and src != dst and key not in seen_edge:
            seen_edge.add(key)
            edges.append(ProofEdge(source_id=src, target_id=dst, relation=relation, justification=why))

    for s in step_specs:
        sid = id_map.get(str(s.get("id") or ""))
        if sid is None:
            continue
        node = next((n for n in step_nodes if n.id == sid), None)
        rel = _rel_for(node.node_type if node else "")
        for dep in (s.get("depends_on") or []):
            dep_id = id_map.get(str(dep))
            if dep_id and order_index.get(dep_id, 1 << 30) < order_index.get(sid, -1):
                _add_edge(dep_id, sid, rel)
            elif str(dep) in cond_map:           # depends_on 里直接写条件 id 也接受
                _add_edge(cond_map[str(dep)], sid, rel, "由题设条件出发。")
        for cid in (s.get("uses_conditions") or []):
            if str(cid) in cond_map:
                _add_edge(cond_map[str(cid)], sid, rel, "由题设条件出发。")

    # 兜底连通:无前提的首步连第一个条件,其余顺接前一步;未被引用的条件连首步
    if step_nodes:
        first = step_nodes[0]
        if cond_nodes and not any(e.target_id == first.id for e in edges):
            _add_edge(cond_nodes[0].id, first.id, _rel_for(first.node_type), "由题设条件出发。")
        for prev, cur in zip(step_nodes, step_nodes[1:]):
            if not any(e.target_id == cur.id for e in edges):
                _add_edge(prev.id, cur.id, _rel_for(cur.node_type), "顺接上一证明步骤。")
        for c in cond_nodes:
            if not any(e.source_id == c.id for e in edges):
                _add_edge(c.id, first.id, _rel_for(first.node_type), "题设条件供后续推理使用。")

    # ---- 确保存在 conclusion,且能追溯到锚点
    concl_nodes = [n for n in step_nodes if n.node_type == "conclusion"]
    if not concl_nodes and step_nodes:
        step_nodes[-1].node_type = "conclusion"
        step_nodes[-1].statement_canonical = {"claim_type": "proof_goal"}
        step_nodes[-1].source_level = "conclusion"
        concl_nodes = [step_nodes[-1]]
    for c in concl_nodes:
        if not c.foundation_anchor_ids and not c.source_refs and foundations:
            c.foundation_anchor_ids = [foundations[0]["id"]]

    # ---- 结论 → 目标(concludes):目标只有入边,自然落在图谱最底层
    for s in step_specs:
        sid = id_map.get(str(s.get("id") or ""))
        if not sid:
            continue
        for graw in (s.get("serves_goals") or []):
            if str(graw) in goal_map:
                _add_edge(sid, goal_map[str(graw)], "concludes", "本结论回答该目标。")
    for gn in goal_nodes:                        # 未被任何结论指向的目标兜底
        if concl_nodes and not any(e.target_id == gn.id for e in edges):
            _add_edge(concl_nodes[-1].id, gn.id, "concludes", "结论回到原题作答。")

    graph = ProofGraph(
        id=new_id("graph"), problem_id=spec.id, pattern_id="general_proof", version=1,
        title=plan.get("title") or (spec.raw_input[:50] if spec.raw_input else "数学证明"),
        change_summary="开放域:LLM 规划 + 确定性组装",
        contexts=[ProofContext(id="ctx_root", assumptions=list(spec.assumptions or []))],
        nodes=nodes, edges=edges, symbols=symbols, obligations=[],
    )
    graph.local_foundations = foundations
    return graph


def _scan_step_objects(text: str) -> list[dict]:
    """从(可能尚未完结的)流式 JSON 文本里,增量提取 steps 数组中已完整的对象。

    手写括号配平扫描(尊重字符串与转义),让前端在模型边生成时就能逐步看到
    "第 1 步、第 2 步…"被规划出来 —— 一步一步生成并解析的核心。
    """
    key = text.find('"steps"')
    if key < 0:
        return []
    arr = text.find("[", key)
    if arr < 0:
        return []
    out: list[dict] = []
    depth = 0
    in_str = escape = False
    start = -1
    for i in range(arr + 1, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = in_str
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    obj = json.loads(text[start:i + 1])
                    if isinstance(obj, dict):
                        out.append(obj)
                except json.JSONDecodeError:
                    pass
                start = -1
        elif ch == "]" and depth == 0:
            break
    return out


def _stream_llm_json(system: str, user: str, max_tokens: int, temperature: float = 0.2,
                     images: list[str] | None = None):
    """流式 JSON 调用:边生成边 yield ('thinking', piece),最后 yield ('data', 解析结果)。

    先尝试流式累积再解析;流式中断或 JSON 不完整时退回 complete_json(自带修复重试)。
    images 非空时把图片随 user 消息发出并选用支持视觉的模型位,让建图模型直接读图。
    """
    client = LLMClient()
    sys_p = system + "\n\n再次强调:只输出一个合法 JSON,不要 markdown 围栏,不要解释文字。"
    heavy = _vision_heavy_flag(images)
    user_content = content_with_images(user, images)
    buf: list[str] = []
    data = None
    stream_error: Exception | None = None
    try:
        yield ("status", "等待上游模型开始流式输出…")
        for piece in client.chat_stream(
                [{"role": "system", "content": sys_p}, {"role": "user", "content": user_content}],
                heavy=heavy, temperature=temperature, max_tokens=max_tokens):
            if piece:
                buf.append(piece)
                yield ("thinking", piece)
        data = extract_json("".join(buf))
    except (ValueError, RuntimeError, LLMNotConfigured) as e:
        stream_error = e
        data = None
    if data is None:                       # 流式失败 / JSON 截断 → 非流式重试
        if not buf and stream_error is not None:
            raise RuntimeError(
                "上游模型在建图阶段没有产生流式输出；"
                f"首段输出前失败/超时: {stream_error}"
            )
        yield ("status", "流式输出不是完整 JSON，正在做一次非流式修复…")
        data = client.complete_json(system, user, heavy=heavy, max_tokens=max_tokens,
                                    images=images)
    yield ("data", data)


def _plan_from_llm_streaming(spec: ProblemSpec, pattern_hint: str = "",
                            images: list[str] | None = None):
    """流式产出 planning 片段与已完整解析的步骤,最后 yield ('plan', data)。

    yield ('thinking', piece)  —— 模型原始输出片段(进度反馈);
    yield ('step', obj)        —— steps 数组里新近完整的一个步骤(逐步生成并解析);
    yield ('plan', data)       —— 完整计划 JSON。
    """
    user_p = (f"题目:\n{spec.raw_input}{pattern_hint}\n\n"
              "请输出该题的证明结构计划 JSON。")
    buf: list[str] = []
    emitted = 0
    for kind, payload in _stream_llm_json(OPEN_PLAN_SYSTEM + _lang_directive(),
                                          user_p, max_tokens=9000, images=images):
        if kind == "thinking":
            buf.append(payload)
            yield ("thinking", payload)
            steps = _scan_step_objects("".join(buf))
            while emitted < len(steps):
                yield ("step", {"index": emitted + 1, **{
                    k: steps[emitted].get(k, "") for k in ("id", "type", "title", "natural", "latex")}})
                emitted += 1
        else:
            yield ("plan", payload)


def iter_generate_graph_open(spec: ProblemSpec, pattern_hint: str = "",
                             images: list[str] | None = None):
    """生成器:planning 阶段流式 yield ('thinking'|'step', payload),最后 yield ('result', (graph, report, mode))。"""
    data = None
    for kind, payload in _plan_from_llm_streaming(spec, pattern_hint, images=images):
        if kind in ("thinking", "step"):
            yield (kind, payload)
        elif kind == "plan":
            data = payload
    if isinstance(data, list):
        data = {"steps": data}
    if not isinstance(data, dict):
        raise ValueError("未能解析出证明结构计划,请重试或把题目叙述得更完整。")
    if data.get("is_provable") is False:
        raise ValueError("这看起来不是一个可证明/可求解的数学命题:" +
                         str(data.get("reason", "请换一道证明题或求解题。")))
    if not data.get("steps"):
        raise ValueError("未能从题目中规划出证明步骤,请把题目叙述得更完整。")

    graph = _plan_to_graph(spec, data)
    report = validate_all(graph)
    if not report["ok"]:
        # 由构造法生成的图理论上应当通过;万一不过,降级标记而非崩溃,结构仍可展示。
        for n in graph.nodes:
            if n.validation_status == "valid":
                n.validation_status = "needs_review"
        graph.change_summary += "(部分校验未通过,已标记复核)"
    yield ("result", (graph, report, "llm_open"))


def generate_graph_open(spec: ProblemSpec) -> tuple[ProofGraph, dict, str]:
    """开放域(非流式封装):任意证明题 → 证明结构计划 → 确定性 ProofGraph。"""
    result = None
    for kind, payload in iter_generate_graph_open(spec):
        if kind == "result":
            result = payload
    if result is None:
        raise ValueError("开放域生成失败:未产出结构图。")
    return result


# ====================================================== Layer 3b: 据结构图重建解答

SOLUTION_SYSTEM = """你是数学讲解者。下面给你一道题已经校验过的"证明结构图"(目标 + 有序节点 +
依赖关系 + 引用的定义/定理)。请严格依据这个结构图,写出一篇完整、流畅、严谨的中文解答。

硬性要求:
1. **分层答案**:digest.layers 给了图谱的逻辑层,图谱有几层,答案就分几大步。
   每一大步用 `### 第 k 步 · 层名` 作小标题,并先用一句"由 节点a、b(上层)→ 得到
   节点c、d(本层)"点明本层的推导关系(节点编号用 digest.steps[].number)。
2. 在每一大步内沿结构图节点顺序展开,每个关键节点对应一小步,不要新增结构图之外的
   跳步,也不要省略关键步骤。
3. 公式用 $...$ 行内、$$...$$ 独立显示;保持记号与结构图一致。
4. 每一步说明依据(引用它依赖的步骤编号与基础定义/定理)。
5. 先点明目标与所用基础,再逐层推进,最后给出结论并以 ∎ 收尾。
6. 只输出解答正文(Markdown),不要复述本提示,不要输出 JSON。"""


def _ordered_nodes(graph: ProofGraph) -> list[ProofNode]:
    depths = graph.topo_depths()
    return sorted(graph.nodes, key=lambda n: (depths.get(n.id, 0),
                                              0 if n.node_type == "goal" else 1, n.id))


def _solution_digest(graph: ProofGraph) -> dict:
    reg = get_registry()
    found = {f.get("id"): f for f in getattr(graph, "local_foundations", []) if isinstance(f, dict)}
    foundations = []
    seen = set()
    for n in graph.nodes:
        for ref in list(n.foundation_anchor_ids) + list(n.source_refs):
            if ref in seen:
                continue
            seen.add(ref)
            item = reg.foundation(ref) or found.get(ref)
            if item:
                foundations.append({"id": ref, "name": item.get("name", ref),
                                    "statement_latex": item.get("statement_latex", "")})
    steps = []
    for n in _ordered_nodes(graph):
        steps.append({
            "id": n.id, "type": n.node_type, "title": n.title,
            "statement_natural": n.statement_natural, "statement_latex": n.statement_latex,
            "justification": n.explanation,
            "depends_on": [graph.node(d).title for d in graph.dependencies(n.id) if graph.node(d)],
            "uses": list(n.source_refs),
        })
    goal_nodes = [n for n in graph.nodes if n.node_type == "goal"]
    goal_text = ";".join(t for t in ((n.statement_natural or n.statement_latex)
                                      for n in goal_nodes) if t)
    from app.exposition.study import stable_numbering, build_layers
    numbering, depths, ordered = stable_numbering(graph)
    for s in steps:
        s["number"] = numbering.get(s["id"])
    steps.sort(key=lambda s: s["number"] or 0)
    layers = [{"step": l["index"] + 1, "title": l["title"], "numbers": l["numbers"]}
              for l in build_layers(graph, numbering, depths, ordered)]
    return {
        "title": graph.title,
        "goal": goal_text or graph.title,
        "goal_latex": goal_nodes[0].statement_latex if goal_nodes else "",
        "foundations": foundations,
        "layers": layers,
        "steps": steps,
    }


def _num_list(nums: list[int]) -> str:
    if _ui_lang() == "en":
        return ", ".join(f"node {n}" for n in nums)
    return "、".join(f"节点{n}" for n in nums)


def _deterministic_solution(graph: ProofGraph):
    """无 LLM 时,据结构图确定性拼出**分层答案**(也是在线失败时的兜底)。

    图谱有几层,答案就分几大步;每层说明"由上层节点 → 推出本层节点"再展开。
    """
    from app.exposition.study import build_study_view

    d = _solution_digest(graph)
    study = build_study_view(graph)
    just_by_node = {s["id"]: s["justification"] for s in d["steps"]}
    en = _ui_lang() == "en"

    yield (f"## Full solution: {d['title']}\n\n" if en
           else f"## 完整解答:{d['title']}\n\n")
    if d["goal"]:
        yield (f"**Goal.** {d['goal']}" if en else f"**目标.** {d['goal']}")
        if d["goal_latex"]:
            yield f"  $${d['goal_latex']}$$"
        yield "\n\n"
    if d["foundations"]:
        yield ("**Definitions / theorems used.**\n" if en else "**所用定义 / 定理.**\n")
        for f in d["foundations"]:
            sep = ": " if en else "："
            tail = f"{sep}${f['statement_latex']}$" if f["statement_latex"] else ""
            yield f"- {f['name']}{tail}\n"
        yield "\n"

    for step in study["layered_answer"]:
        yield (f"### Step {step['step']} · {step['title']}\n\n" if en
               else f"### 第 {step['step']} 步 · {step['title']}\n\n")
        if step["from_numbers"]:
            if en:
                yield (f"> From {_num_list(step['from_numbers'])} (previous layers) "
                       f"→ obtain {_num_list(step['to_numbers'])} (this layer)\n\n")
            else:
                yield (f"> 由 {_num_list(step['from_numbers'])}(上层)"
                       f"→ 得到 {_num_list(step['to_numbers'])}(本层)\n\n")
        else:
            yield ("> Set up the problem (goal, givens, definitions)\n\n" if en
                   else "> 建立问题环境(目标、已知、定义)\n\n")
        for nb in step["nodes"]:
            if nb["node_type"] == "goal":
                continue
            label = f"node {nb['number']}" if en else f"节点{nb['number']}"
            head = (f"**({label}) {nb['title']}.** " if nb["title"]
                    else f"**({label})** ")
            yield head + (nb["natural"] or "")
            if nb["latex"]:
                yield f"  $${nb['latex']}$$"
            j = just_by_node.get(nb["node_id"])
            if j:
                yield (f"\n*Reason:* {j}" if en else f"\n*依据:* {j}")
            yield "\n\n"
    yield ("Hence the goal is proved. ∎\n" if en else "因此目标得证。∎\n")


def synthesize_solution(graph: ProofGraph, spec: ProblemSpec | None = None,
                        images: list[str] | None = None):
    """生成器:据已校验的结构图,流式产出一篇完整流畅的解答(token 片段)。

    LLM 可用时让模型据结构图重建解答;不可用 / 失败时回退确定性拼装。始终有输出。
    images 非空时把原始题图一并发给解答模型(走支持视觉的模型位),
    让它据图核对数值/图形,避免纯文本转写丢失图中信息导致解答出错。
    """
    client = LLMClient()
    if not client.configured:
        yield from _deterministic_solution(graph)
        return
    digest = _solution_digest(graph)
    heavy = _vision_heavy_flag(images)
    messages = [{"role": "system", "content": SOLUTION_SYSTEM + _lang_directive()},
                {"role": "user",
                 "content": content_with_images(json.dumps(digest, ensure_ascii=False), images)}]
    produced = False
    failed_midway = False
    try:
        for piece in client.chat_stream(messages, heavy=heavy, temperature=0.3, max_tokens=6000):
            if piece:
                produced = True
                yield piece
    except (RuntimeError, LLMNotConfigured):
        failed_midway = produced
        produced = False
    if not produced:
        # 完全没产出 → 直接确定性重建;中途断流 → 补一份完整的确定性版本,
        # 保证用户永远拿到一篇完整解答(结构图是事实来源,重建不依赖在线服务)。
        if failed_midway:
            yield "\n\n---\n\n> 在线生成中断,以下为据结构图确定性重建的完整解答。\n\n"
        yield from _deterministic_solution(graph)


# ================================================================ trace(纯图算法)

def trace_node(graph: ProofGraph, node_id: str) -> dict:
    """反向 BFS 到 foundation 锚点。不调用 LLM,毫秒级。"""
    reg = get_registry()
    start = graph.node(node_id)
    if start is None:
        raise ValueError(f"节点不存在: {node_id}")
    visited: dict[str, int] = {node_id: 0}
    order = [node_id]
    frontier = [node_id]
    while frontier:
        nxt: list[str] = []
        for nid in frontier:
            for e in graph.in_edges(nid):
                if e.source_id not in visited:
                    visited[e.source_id] = visited[nid] + 1
                    order.append(e.source_id)
                    nxt.append(e.source_id)
        frontier = nxt

    local = {f.get("id"): f for f in getattr(graph, "local_foundations", []) if isinstance(f, dict)}
    chain = []
    anchors: dict[str, dict] = {}
    for nid in order:
        node = graph.node(nid)
        if not node:
            continue
        entry = {"node_id": nid, "title": node.title, "level": visited[nid],
                 "node_type": node.node_type, "statement_latex": node.statement_latex,
                 "source_refs": node.source_refs,
                 "is_anchor": bool(node.foundation_anchor_ids or
                                   (node.source_refs and not graph.in_edges(nid)))}
        chain.append(entry)
        for ref in set(node.foundation_anchor_ids) | set(node.source_refs):
            item = reg.foundation(ref) or local.get(ref)
            if item:
                anchors[ref] = {"id": ref, "name": item.get("name", ref),
                                "kind": item.get("kind", "foundation"),
                                "statement_latex": item.get("statement_latex", ""),
                                "explanation": item.get("explanation", "")}
    edges = [{"source_id": e.source_id, "target_id": e.target_id,
              "relation": e.relation, "justification": e.justification}
             for e in graph.edges
             if e.source_id in visited and e.target_id in visited]
    return {"root": node_id, "chain": chain, "edges": edges,
            "foundation_anchors": list(anchors.values())}


# ================================================================ 调试追问 → GraphPatch

DEBUG_SYSTEM = """你是证明调试器。用户针对证明图中某个节点提出质疑/问题。
你要:1) 直接回答(中文,引用具体数学事实);2) 判断该节点是否确有错误。
若有错误,给出补丁。输出 JSON:
{"answer": str, "node_has_error": bool,
 "patch": null | {"replace_nodes": [完整节点对象], "add_nodes": [...], "add_edges": [...],
                  "remove_edges": [{"source_id","target_id"}], "change_summary": str}}
补丁中的节点字段与 ProofGraph 节点一致;source_refs 只能用提供的 Registry id。"""


def debug_node(graph: ProofGraph, node_id: str, question: str) -> dict:
    node = graph.node(node_id)
    if node is None:
        raise ValueError(f"节点不存在: {node_id}")
    reg = get_registry()
    client = LLMClient()

    if not client.configured:
        # demo 回退:用节点自带的 pitfalls / explanation 回答
        parts = []
        if node.pitfalls:
            parts.append("该节点标注的易错点:" + ";".join(node.pitfalls))
        if node.explanation:
            parts.append(node.explanation)
        ctx = graph.context(node.context_id)
        if ctx and ctx.assumptions:
            parts.append("当前上下文假设:" + ";  ".join(ctx.assumptions))
        deps = [graph.node(d).title for d in graph.dependencies(node_id) if graph.node(d)]
        if deps:
            parts.append("它依赖于:" + "、".join(deps))
        answer = ("(demo 模式,基于图谱元数据回答)\n" +
                  ("\n".join(parts) if parts else "该节点暂无附加说明。配置 LLM 后可获得针对性分析。"))
        return {"answer": answer, "node_has_error": False, "patch": None,
                "new_graph": None, "invalidated": []}

    ctx = graph.context(node.context_id)
    payload = {
        "question": question,
        "node": node.to_dict(),
        "context": ctx.to_dict() if ctx else None,
        "dependencies": [graph.node(d).to_dict() for d in graph.dependencies(node_id)
                         if graph.node(d)],
        "dependents_titles": [graph.node(d).title for d in graph.dependents(node_id)
                              if graph.node(d)],
        "registry_ids": list(reg.foundations.keys()),
    }
    data = client.complete_json(DEBUG_SYSTEM, json.dumps(payload, ensure_ascii=False),
                                heavy=True, max_tokens=5000)
    result = {"answer": data.get("answer", ""), "node_has_error": bool(data.get("node_has_error")),
              "patch": data.get("patch"), "new_graph": None, "invalidated": []}
    if data.get("patch"):
        patch = GraphPatch.from_dict(data["patch"])
        new_graph, invalidated = apply_patch(graph, patch)
        report = validate_all(new_graph)
        if report["ok"] or len(report["errors"]) == 0:
            result["new_graph"] = new_graph
            result["invalidated"] = invalidated
        else:
            result["answer"] += ("\n\n(生成的补丁未通过校验,已丢弃:"
                                 + json.dumps(report["errors"][:3], ensure_ascii=False) + ")")
            result["patch"] = None
    return result


# ================================================================ 阶段编排(事件流)

def run_pipeline(raw_input: str, images: list[str] | None = None):
    """生成器:产出工具调用风格事件,供 SSE 直接转发。

    事件: {type: tool_call|tool_result|pipeline_done|pipeline_error, name, ...}
    images(data: URI 列表)非空时,解析/建图/解答各阶段都把原始题图一并发给
    支持视觉的模型,确保带图题目真正"看图"生成,而非依赖纯文本转写。
    """
    en = _ui_lang() == "en"
    yield {"type": "tool_call", "name": "parse_problem",
           "label": "Parse problem / detect pattern" if en else "解析题目 / 识别问题模式"}
    try:
        spec = parse_problem(raw_input, images=images)
    except Exception as e:  # noqa: BLE001
        yield {"type": "pipeline_error", "stage": "parse", "message": str(e)}
        return
    yield {"type": "tool_result", "name": "parse_problem",
           "summary": f"pattern = {spec.pattern_id or ('unrecognized' if en else '未识别')}",
           "data": spec.to_dict()}

    yield {"type": "tool_call", "name": "generate_graph",
           "label": "Generate proof structure (model thinking)…" if en else "生成证明结构图(模型思考中)…"}
    try:
        # 模板路径与开放域统一流式:把模型"思考进度"实时转发给前端
        graph = report = mode = None
        for kind, payload in iter_generate_graph(spec, images=images):
            if kind == "thinking":
                yield {"type": "thinking", "stage": "plan", "content": payload}
            elif kind == "status":
                yield {"type": "tool_result", "name": "generate_graph",
                       "summary": payload}
            elif kind == "step":
                yield {"type": "plan_step", "step": payload}
            elif kind == "result":
                graph, report, mode = payload
        if graph is None:
            raise ValueError("Graph generation produced no result." if en else "结构图生成未产出结果。")
    except Exception as e:  # noqa: BLE001
        yield {"type": "pipeline_error", "stage": "generate", "message": str(e)}
        return
    if en:
        _mode_label = {"golden_demo": "demo golden graph", "llm_open": "LLM open-domain",
                       "llm": "LLM template"}.get(mode, "LLM")
        _gsum = f"{len(graph.nodes)} nodes / {len(graph.edges)} edges ({_mode_label})"
    else:
        _mode_label = {"golden_demo": "demo 黄金图谱", "llm_open": "LLM 开放域生成",
                       "llm": "LLM 模板生成"}.get(mode, "LLM 生成")
        _gsum = f"{len(graph.nodes)} 节点 / {len(graph.edges)} 边({_mode_label})"
    yield {"type": "tool_result", "name": "generate_graph", "summary": _gsum}

    yield {"type": "tool_call", "name": "validate_graph",
           "label": "Three-layer validation (schema / structure / math lint)" if en
                    else "三层校验(schema / 图结构 / 数学 lint)"}
    yield {"type": "tool_result", "name": "validate_graph",
           "summary": (("all passed" if en else "全部通过") if report.get("ok")
                       else (f"{len(report.get('errors', []))} errors / {len(report.get('warnings', []))} warnings" if en
                             else f"{len(report.get('errors', []))} 错误 / {len(report.get('warnings', []))} 警告")),
           "data": report}

    yield {"type": "pipeline_done", "graph": graph.to_dict(),
           "problem_spec": spec.to_dict(), "validation": report, "mode": mode}
