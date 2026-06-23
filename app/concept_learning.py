"""Traceable concept learning workflow: topic -> ConceptAtlas -> explanation."""
from __future__ import annotations

import json

from app.core.config import lang as ui_lang
from app.core.llm_client import LLMClient, LLMNotConfigured, extract_json
from app.ir import ConceptAnchor, ConceptAtlas, ConceptClaim, ConceptRelation, ConceptSection, new_id
from app.registry import get_registry
from app.storage import lessons

# 概念学习的 0-6 层结构:溯源概念 → 溯源概念性质 → 逻辑步骤 → 当前概念。
# 每一层都有固定的 key、层号 layer、中英文标题与一句话指引,贯穿后端生成、
# 校验、Markdown 渲染与前端"概念阅读器"的分层排版。
CONCEPT_LAYERS = [
    {"key": "source_concepts", "layer": 0, "band": "trace",
     "zh": "溯源概念", "en": "Source Concepts",
     "zh_hint": "本概念赖以建立的定义、定理、知识点库条目与本地生成基础。",
     "en_hint": "Definitions, theorems, knowledge-base entries and local foundations this concept is built on."},
    {"key": "source_properties", "layer": 1, "band": "trace",
     "zh": "溯源概念性质", "en": "Source Concept Properties",
     "zh_hint": "这些溯源概念有哪些关键性质、适用条件、反例与边界。",
     "en_hint": "Key properties, applicable conditions, counterexamples and boundaries of the source concepts."},
    {"key": "definition_environment", "layer": 2, "band": "current",
     "zh": "当前概念定义环境", "en": "Definition Environment",
     "zh_hint": "当前概念在哪个环境里讨论,需要哪些对象和假设。",
     "en_hint": "The setting in which the current concept is discussed: required objects and assumptions."},
    {"key": "definition", "layer": 3, "band": "current",
     "zh": "当前概念定义", "en": "Current Definition",
     "zh_hint": "正式定义、组成部分、定义条件。",
     "en_hint": "Formal definition, components, and defining conditions."},
    {"key": "properties", "layer": 4, "band": "current",
     "zh": "当前概念性质", "en": "Current Properties",
     "zh_hint": "由定义推出的基本性质、可操作判断、等价表述。",
     "en_hint": "Basic properties derived from the definition, operational tests, and equivalent statements."},
    {"key": "connections", "layer": 5, "band": "related",
     "zh": "关联概念", "en": "Related Concepts",
     "zh_hint": "与当前概念相邻、推广、特例或易混的概念。",
     "en_hint": "Concepts that generalize, specialize, neighbor or are easily confused with this one."},
    {"key": "examples", "layer": 6, "band": "examples",
     "zh": "例子 / 非例 / 易错点", "en": "Examples / Non-examples / Pitfalls",
     "zh_hint": "用例子、非例与常见错误检验理解。",
     "en_hint": "Examples, non-examples and common mistakes that test understanding."},
]
LAYER_BY_KEY = {item["key"]: item for item in CONCEPT_LAYERS}
LAYER_ORDER = [item["key"] for item in CONCEPT_LAYERS]
REQUIRED_SECTION_KEYS = set(LAYER_ORDER)

# 旧 key / LLM 常见别名 → 新的分层 key,保证历史数据与模型输出都能落到 0-6 层。
SECTION_KEY_ALIASES = {
    "intuition": "definition_environment",
    "components": "definition",
    "non_examples": "examples",
    "pitfalls": "examples",
    "summary": "properties",
    "relations": "connections",
    "related": "connections",
    "sources": "source_concepts",
    "prerequisites": "source_concepts",
    "prerequisite_properties": "source_properties",
    "environment": "definition_environment",
    "setup": "definition_environment",
}


def canonical_layer_key(key: str) -> str:
    key = (key or "").strip()
    if key in LAYER_BY_KEY:
        return key
    return SECTION_KEY_ALIASES.get(key, key)


def layer_index_for(key: str, fallback: int = -1) -> int:
    info = LAYER_BY_KEY.get(canonical_layer_key(key))
    return info["layer"] if info else fallback


def _layer_title(key: str, en: bool) -> str:
    info = LAYER_BY_KEY.get(canonical_layer_key(key))
    if not info:
        return key
    return info["en"] if en else info["zh"]


_LAYER_SPEC_ZH = "\n".join(
    f"- 第 {it['layer']} 层 key={it['key']}:{it['zh']} —— {it['zh_hint']}"
    for it in CONCEPT_LAYERS)
_LAYER_SPEC_EN = "\n".join(
    f"- Layer {it['layer']} key={it['key']}: {it['en']} — {it['en_hint']}"
    for it in CONCEPT_LAYERS)

ATLAS_SYSTEM_ZH = """你是 MathWeaver 的概念学习设计师。给定一个数学概念,生成一个可追溯的 ConceptAtlas。
只输出合法 JSON,不要 Markdown。

核心逻辑(务必遵守):按"溯源概念 → 溯源概念性质 → 逻辑步骤 → 当前概念"的顺序展开,
sections 必须严格对应下面 7 个分层,key 与 layer 都要填写,顺序从 0 到 6:
""" + _LAYER_SPEC_ZH + """

写作要求:
1. 严格只用上面 7 个 section key,且每个 section 填写正确的 layer(0-6)。
2. 先讲溯源概念及其性质(第 0、1 层),再进入当前概念的环境、定义、性质(第 2、3、4 层),最后给关联概念与例子(第 5、6 层)。
3. 不要只写文章;把讲解拆成可追溯的 claims,每个 section 至少 1 个 claim。
4. anchors 是知识出发点,包括定义、定理、知识点库条目、标准例子;第 0、1 层应主要引用 anchors。
5. 每个 claim 必须填写 source_refs,引用 anchors 中已有的 id。
6. 如果某个说法没有可靠来源,可以放入 anchors,kind 写 local_foundation,source 写 generated,confidence 低于 0.7。
7. 严禁把没有来源的关键结论伪装成已知事实。
8. 所有公式使用 LaTeX,行内公式用 $...$。
9. concept_graph 必须包含中心概念、溯源概念 anchors、关联概念 relations、章节和关键 claims 的节点与边。

JSON:
{
 "topic": "概念名",
 "title": "学习标题",
 "summary": "一句话总览",
 "anchors": [{"id":"DEF-xxx 或 KP-xxx 或 LOCAL-xxx","kind":"registry_foundation|knowledge_point|exercise|local_foundation","name":"知识出发点名称","statement_latex":"定义/定理公式，可空","explanation":"这条知识说明了什么","source":"registry|knowledge_base|generated","confidence":0.0,"depends_on":["其它 anchor id"],"examples":["例子"],"non_examples":["非例"]}],
 "prerequisites": ["前置概念名称"],
 "sections": [{"key":"source_concepts|source_properties|definition_environment|definition|properties|connections|examples","layer":0,"title":"小标题","blocks":["面向学生的解释段落"],"source_refs":["anchor id"],"depends_on":["其它 section key 或 anchor id"],"claims":[{"id":"claim_1","text":"本节关键断言","latex":"可选公式","source_refs":["anchor id"],"depends_on":["其它 claim id 或 anchor id"],"role":"definition|intuition|example|warning|consequence|property"}]}],
 "relations": [{"source":"概念A","target":"概念B","relation":"depends_on|generalizes|specializes|is_part_of|contrasts_with","explanation":"关系说明","source_refs":["anchor id"]}],
 "practice": [{"question":"小练习","hint":"提示","answer":"简答","source_refs":["anchor id"]}],
 "concept_graph": {"nodes":[{"id":"node id","label":"显示名","kind":"topic|source|related|section|claim","ref_id":"对应 anchor/section/claim id 可空"}],"edges":[{"source":"node id","target":"node id","relation":"grounds|depends_on|explains|supports|relates_to","explanation":"边说明"}]}
}"""

ATLAS_SYSTEM_EN = """You are MathWeaver's concept-learning designer. Given a math concept, create a traceable ConceptAtlas.
Output valid JSON only, no Markdown.

Core logic (must follow): unfold the concept as "source concepts -> properties of source concepts -> logical steps -> current concept".
sections MUST map exactly onto the following 7 layers; fill both key and layer, ordered 0 to 6:
""" + _LAYER_SPEC_EN + """

Writing requirements:
1. Use only the 7 section keys above and set the correct layer (0-6) on each section.
2. Start from source concepts and their properties (layers 0,1), then build the current concept's environment, definition and properties (layers 2,3,4), and finish with related concepts and examples (layers 5,6).
3. Do not write only prose; split key explanations into traceable claims, at least one per section.
4. anchors are knowledge starting points: definitions, theorems, knowledge-base entries and examples; layers 0 and 1 should mainly cite anchors.
5. Every claim must fill source_refs with ids from anchors.
6. If a claim has no reliable source, add a LOCAL-* anchor with kind=local_foundation, source=generated, confidence below 0.7.
7. Do not disguise unsupported key conclusions as established facts.
8. Use LaTeX with inline $...$ where useful.
9. concept_graph must include nodes and edges for the central concept, provenance anchors, related concepts, sections, and key claims.

JSON:
{
 "topic": "concept",
 "title": "learning title",
 "summary": "one-sentence overview",
 "anchors": [{"id":"DEF-xxx or KP-xxx or LOCAL-xxx","kind":"registry_foundation|knowledge_point|exercise|local_foundation","name":"anchor name","statement_latex":"optional formula","explanation":"what this anchor says","source":"registry|knowledge_base|generated","confidence":0.0,"depends_on":["anchor id"],"examples":["example"],"non_examples":["non-example"]}],
 "prerequisites": ["prerequisite"],
 "sections": [{"key":"source_concepts|source_properties|definition_environment|definition|properties|connections|examples","layer":0,"title":"section title","blocks":["student-facing paragraph"],"source_refs":["anchor id"],"depends_on":["section key or anchor id"],"claims":[{"id":"claim_1","text":"key claim","latex":"optional formula","source_refs":["anchor id"],"depends_on":["claim id or anchor id"],"role":"definition|intuition|example|warning|consequence|property"}]}],
 "relations": [{"source":"concept A","target":"concept B","relation":"depends_on|generalizes|specializes|is_part_of|contrasts_with","explanation":"relationship","source_refs":["anchor id"]}],
 "practice": [{"question":"exercise","hint":"hint","answer":"short answer","source_refs":["anchor id"]}],
 "concept_graph": {"nodes":[{"id":"node id","label":"display name","kind":"topic|source|related|section|claim","ref_id":"optional anchor/section/claim id"}],"edges":[{"source":"node id","target":"node id","relation":"grounds|depends_on|explains|supports|relates_to","explanation":"edge explanation"}]}
}"""


def _anchor_dict(anchor: ConceptAnchor) -> dict:
    return anchor.to_dict()


def _anchors_from_registry(topic: str) -> list[ConceptAnchor]:
    reg = get_registry()
    low = topic.lower()
    hits = []
    for item in reg.foundations.values():
        text = " ".join(str(item.get(k, "")) for k in
                        ("id", "name", "statement_latex", "explanation")).lower()
        if low in text or topic in str(item.get("name", "")):
            hits.append(ConceptAnchor(
                id=item["id"], kind="registry_foundation",
                name=item.get("name", item["id"]),
                statement_latex=item.get("statement_latex", ""),
                explanation=item.get("explanation", ""),
                source="registry", confidence=1.0,
                depends_on=item.get("depends_on") or item.get("prerequisites") or [],
                examples=item.get("examples") or [],
                non_examples=item.get("non_examples") or [],
            ))
    return hits[:8]


def _anchors_from_knowledge_base(topic: str) -> list[ConceptAnchor]:
    try:
        kp = lessons.knowledge_point(topic)
    except Exception:  # noqa: BLE001
        return []
    if not kp or not (kp.get("content") or kp.get("exercises") or kp.get("lessons")):
        return []
    return [ConceptAnchor(
        id=f"KP-{topic}", kind="knowledge_point", name=topic,
        explanation=kp.get("content", ""), source="knowledge_base",
        confidence=0.95 if kp.get("content") else 0.75,
        examples=[(ex.get("question") or "")[:160] for ex in kp.get("exercises", [])[:3]],
    )]


def resolve_concept_anchors(topic: str) -> list[ConceptAnchor]:
    anchors, seen = [], set()
    for a in _anchors_from_registry(topic) + _anchors_from_knowledge_base(topic):
        if a.id and a.id not in seen:
            anchors.append(a)
            seen.add(a.id)
    if not anchors:
        anchors.append(ConceptAnchor(
            id=f"LOCAL-{topic}", kind="local_foundation", name=topic,
            explanation=f"{topic} 的本次概念学习起点;配置知识库后可替换为已验证来源。",
            source="generated", confidence=0.55,
        ))
    return anchors


def _claim(cid: str, text: str, refs: list[str], role: str = "") -> ConceptClaim:
    return ConceptClaim(id=cid, text=text, source_refs=list(refs), role=role)


def _kp_body(statement_latex: str, explanation: str) -> str:
    parts = []
    stmt = (statement_latex or "").strip()
    expl = (explanation or "").strip()
    if stmt:
        parts.append(f"${stmt}$")
    if expl:
        parts.append(expl)
    return "\n\n".join(parts).strip()


def _topic_knowledge_body(atlas: ConceptAtlas) -> str:
    """把当前概念的概览 + 正式定义拼成知识点讲解正文。"""
    def_text = ""
    for sec in atlas.sections:
        if canonical_layer_key(sec.key) == "definition":
            if sec.blocks:
                def_text = sec.blocks[0]
            elif sec.claims:
                def_text = sec.claims[0].text
            break
    return "\n\n".join(x.strip() for x in (atlas.summary, def_text) if (x or "").strip()).strip()


def persist_concept_knowledge(atlas: ConceptAtlas) -> list[str]:
    """Agent 行为:把概念学习用到的知识出发点与关联概念回填知识点库 kp_points。

    当前概念、每个具名知识出发点、第 5 层关联概念都会成为可点击的知识点条目。
    已有人工讲解(content 非空)的条目不覆盖,只补空白或新建,做到「根据题目
    自动往知识点库里补条目」而不破坏教师已经写好的内容。
    """
    written: list[str] = []
    items: list[tuple[str, str]] = []
    topic = (atlas.topic or "").strip()
    if topic:
        items.append((topic, _topic_knowledge_body(atlas)))
    for a in atlas.anchors:
        name = (a.name or "").strip()
        if not name or name == (a.id or "").strip():
            continue
        items.append((name, _kp_body(a.statement_latex, a.explanation)))
    for r in atlas.relations:
        name = (r.target or "").strip()
        if name and name != topic:
            items.append((name, (r.explanation or "").strip()))
    seen: set[str] = set()
    for name, content in items:
        if name in seen:
            continue
        seen.add(name)
        try:
            existing = lessons.get_kp_by_name(name)
            if existing and (existing.get("content") or "").strip():
                continue  # 不覆盖教师已写的讲解
            lessons.upsert_knowledge_point(name, content.strip())
            written.append(name)
        except Exception:  # noqa: BLE001
            continue
    return written


ANSWER_LAYER_META = {
    "source_concepts": {
        "answer_role": "provenance",
        "question_types": ["what_is", "why", "how_to_use"],
        "prompt": "回答这个概念从哪里来,依赖哪些前置概念。",
    },
    "source_properties": {
        "answer_role": "source_properties",
        "question_types": ["why", "how_to_use", "debug_misconception"],
        "prompt": "说明前置概念里哪些性质、条件、边界会被当前回答用到。",
    },
    "definition_environment": {
        "answer_role": "scope_conditions",
        "question_types": ["what_is", "how_to_use", "debug_misconception"],
        "prompt": "先限定讨论对象、环境、条件和默认假设。",
    },
    "definition": {
        "answer_role": "definition",
        "question_types": ["what_is", "why", "compare", "how_to_use", "debug_misconception"],
        "prompt": "给出当前概念的核心定义和必要组成部分。",
    },
    "properties": {
        "answer_role": "consequences",
        "question_types": ["why", "compare", "how_to_use", "debug_misconception"],
        "prompt": "解释由定义推出的性质、判别方式和可操作结论。",
    },
    "connections": {
        "answer_role": "comparison",
        "question_types": ["compare", "what_is"],
        "prompt": "连接上下位概念、相邻概念和易混概念,用于比较回答。",
    },
    "examples": {
        "answer_role": "application_check",
        "question_types": ["what_is", "how_to_use", "debug_misconception", "compare"],
        "prompt": "用例子、反例和常见错误检查回答是否真正落地。",
    },
}

ANSWER_ROUTES = {
    "what_is": ["definition", "definition_environment", "source_concepts",
                "source_properties", "properties", "examples"],
    "why": ["source_concepts", "source_properties", "definition_environment",
            "definition", "properties"],
    "compare": ["definition", "properties", "connections", "examples"],
    "how_to_use": ["definition_environment", "definition", "properties", "examples"],
    "debug_misconception": ["examples", "definition_environment", "definition", "properties"],
}

ANSWER_ROUTE_META = {
    "what_is": {
        "zh": "是什么",
        "en": "What is it?",
        "zh_goal": "先固定定义,再补来源、性质和例证。",
        "en_goal": "Start from the definition, then add source, properties and examples.",
    },
    "why": {
        "zh": "为什么",
        "en": "Why?",
        "zh_goal": "从来源和条件解释结论为什么成立。",
        "en_goal": "Explain why it holds from sources, conditions and consequences.",
    },
    "compare": {
        "zh": "比较区别",
        "en": "Compare",
        "zh_goal": "用定义、性质、关联概念和例子区分边界。",
        "en_goal": "Use definitions, properties, relations and examples to separate boundaries.",
    },
    "how_to_use": {
        "zh": "怎么用",
        "en": "How to use",
        "zh_goal": "按环境、定义、性质、例子组织可操作步骤。",
        "en_goal": "Organize usable steps by setting, definition, properties and examples.",
    },
    "debug_misconception": {
        "zh": "排查误解",
        "en": "Debug misconception",
        "zh_goal": "先看例子和反例,再回到定义与性质校正。",
        "en_goal": "Check examples and non-examples, then correct through definition and properties.",
    },
}


def _build_legacy_concept_graph(atlas: ConceptAtlas) -> dict:
    """Build an explicit concept graph: sources -> sections -> claims -> topic/relations."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def add_node(nid: str, label: str, kind: str, ref_id: str = ""):
        if nid and nid not in nodes:
            nodes[nid] = {"id": nid, "label": label or nid, "kind": kind, "ref_id": ref_id}

    def add_edge(src: str, dst: str, relation: str, explanation: str = ""):
        if src and dst and src != dst:
            edges.append({"source": src, "target": dst, "relation": relation,
                          "explanation": explanation})

    topic_id = "topic"
    add_node(topic_id, atlas.topic or atlas.title, "topic", atlas.topic)
    for a in atlas.anchors:
        nid = f"source:{a.id}"
        add_node(nid, a.name or a.id, "source", a.id)
        add_edge(nid, topic_id, "grounds", "知识出发点支撑中心概念。")
        for dep in a.depends_on:
            dep_id = f"source:{dep}"
            add_node(dep_id, dep, "source", dep)
            add_edge(dep_id, nid, "depends_on", "溯源概念之间的依赖。")
    for sec in atlas.sections:
        sid = f"section:{sec.key or sec.title}"
        add_node(sid, sec.title or sec.key, "section", sec.key)
        add_edge(topic_id, sid, "explains", "中心概念展开为学习章节。")
        for ref in sec.source_refs:
            add_edge(f"source:{ref}", sid, "supports", "章节依据该知识出发点。")
        for claim in sec.claims:
            cid = f"claim:{claim.id or len(nodes)}"
            add_node(cid, claim.text[:48] or claim.id, "claim", claim.id)
            add_edge(sid, cid, "contains", "章节包含这个关键断言。")
            for ref in claim.source_refs:
                add_edge(f"source:{ref}", cid, "supports", "关键断言可追溯到该来源。")
    for rel in atlas.relations:
        target = rel.target or rel.source
        rid = f"related:{target}"
        add_node(rid, target, "related", target)
        add_edge(topic_id, rid, rel.relation or "relates_to", rel.explanation)
        for ref in rel.source_refs:
            add_edge(f"source:{ref}", rid, "supports", "关联概念关系有来源依据。")
    return {"nodes": list(nodes.values()), "edges": edges}


def build_concept_graph(atlas: ConceptAtlas) -> dict:
    """Build a compact 0-6 concept-answer graph.

    This follows the same discipline as the proof graph builder: one visible
    logical spine, with evidence attached as metadata/detail nodes. The UI can
    draw the visible spine while still inspecting hidden section/claim evidence.
    """
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    seen_edges: set[tuple[str, str, str]] = set()
    en = ui_lang() == "en"

    def add_node(nid: str, label: str, kind: str, ref_id: str = "", **extra):
        if not nid:
            return
        node = nodes.setdefault(nid, {
            "id": nid,
            "label": label or nid,
            "kind": kind,
            "ref_id": ref_id,
        })
        node.update({k: v for k, v in extra.items() if v is not None})

    def add_edge(src: str, dst: str, relation: str, explanation: str = "", **extra):
        if not src or not dst or src == dst:
            return
        key = (src, dst, relation)
        if key in seen_edges:
            return
        seen_edges.add(key)
        edge = {
            "source": src,
            "target": dst,
            "relation": relation,
            "explanation": explanation,
        }
        edge.update(extra)
        edges.append(edge)

    topic_id = "topic"
    question_id = "question"
    answer_id = "answer"
    add_node(topic_id, atlas.topic or atlas.title, "topic", atlas.topic,
             layer=3, layer_key="definition", graph_role="concept",
             answer_role="definition", visible=True, summary=atlas.summary)
    add_node(question_id, "用户问题", "question", "",
             graph_role="entry", answer_role="question",
             question_types=sorted(ANSWER_ROUTES), visible=True)
    add_node(answer_id, "组织回答", "answer", atlas.topic,
             graph_role="output", answer_role="compose",
             question_types=sorted(ANSWER_ROUTES), visible=True)

    layer_nodes: dict[str, str] = {}
    for item in CONCEPT_LAYERS:
        key = item["key"]
        meta = ANSWER_LAYER_META[key]
        lid = f"answer:{item['layer']}"
        layer_nodes[key] = lid
        add_node(
            lid, f"{item['layer']} {item['en' if en else 'zh']}", "answer_layer", key,
            layer=item["layer"], layer_key=key, band=item["band"],
            answer_role=meta["answer_role"],
            question_types=meta["question_types"],
            prompt=meta["prompt"], graph_role="spine", visible=True,
        )

    ordered_layer_ids = [layer_nodes[item["key"]] for item in CONCEPT_LAYERS]
    add_edge(question_id, ordered_layer_ids[0], "answer_starts",
             "回答先进入 0-6 概念组织层。", answer_flow=True,
             display="spine", visible=True)
    for left_key, right_key in zip(LAYER_ORDER, LAYER_ORDER[1:]):
        if left_key == "definition" and right_key == "properties":
            continue
        left, right = layer_nodes[left_key], layer_nodes[right_key]
        add_edge(left, right, "answer_next",
                 "默认回答顺序: 溯源概念 -> 溯源性质 -> 定义环境 -> 定义 -> 性质 -> 关联 -> 例证。",
                 answer_flow=True, display="spine", visible=True)
    add_edge(layer_nodes["definition"], topic_id, "defines",
             "第 3 层给出当前概念的正式定义。", answer_flow=True,
             display="spine", visible=True)
    add_edge(topic_id, layer_nodes["properties"], "yields",
             "定义推出性质、判别方式和可操作结论。", answer_flow=True,
             display="spine", visible=True)
    add_edge(ordered_layer_ids[-1], answer_id, "answer_compose",
             "例子、反例和易错点校验后组织成最终回答。", answer_flow=True,
             display="spine", visible=True)

    for anchor in atlas.anchors:
        source_id = f"source:{anchor.id}"
        add_node(source_id, anchor.name or anchor.id, "source", anchor.id,
                 layer=0, answer_role="provenance",
                 graph_role="source", visible=True, source=anchor.source,
                 confidence=anchor.confidence,
                 question_types=ANSWER_LAYER_META["source_concepts"]["question_types"])
        add_edge(source_id, layer_nodes["source_concepts"], "grounds",
                 "知识出发点回答当前概念从哪里来。", display="support",
                 visible=True)
        for dep in anchor.depends_on:
            dep_id = f"source:{dep}"
            add_node(dep_id, dep, "source", dep, layer=0,
                     answer_role="provenance", graph_role="source", visible=True)
            add_edge(dep_id, source_id, "depends_on", "知识出发点之间的依赖。",
                     display="support", visible=True)

    section_by_key: dict[str, ConceptSection] = {}

    for sec in atlas.sections:
        key = canonical_layer_key(sec.key)
        layer = layer_index_for(key, sec.layer)
        section_by_key.setdefault(key, sec)
        meta = ANSWER_LAYER_META.get(key, {})
        sid = f"section:{key or sec.title}"
        add_node(sid, sec.title or sec.key, "section", key,
                 layer=layer, layer_key=key,
                 answer_role=meta.get("answer_role", ""),
                 graph_role="evidence", visible=False,
                 source_refs=list(sec.source_refs or []),
                 question_types=meta.get("question_types", []))
        if key in layer_nodes:
            add_edge(layer_nodes[key], sid, "materializes",
                     "0-6 回答层由对应章节内容展开。", display="detail",
                     visible=False)
        for ref in sec.source_refs:
            add_edge(f"source:{ref}", sid, "supports",
                     "章节依据该知识出发点。", display="detail", visible=False)
        for claim in sec.claims:
            cid = f"claim:{claim.id or len(nodes)}"
            add_node(cid, claim.text[:48] or claim.id, "claim", claim.id,
                     layer=layer, layer_key=key,
                     answer_role=claim.role or meta.get("answer_role", ""),
                     graph_role="evidence", visible=False,
                     latex=claim.latex,
                     source_refs=list(claim.source_refs or []),
                     question_types=meta.get("question_types", []))
            if key in layer_nodes:
                add_edge(sid, cid, "contains",
                         "章节包含这个关键断言。", display="detail",
                         visible=False)
                add_edge(cid, layer_nodes[key], "answers_with",
                         "回答该层问题时可以使用这个关键断言。", display="detail",
                         visible=False)
            for ref in claim.source_refs:
                add_edge(f"source:{ref}", cid, "supports",
                         "关键断言可追溯到该来源。", display="detail",
                         visible=False)
            for dep in claim.depends_on:
                dep = str(dep or "").strip()
                if dep:
                    add_edge(f"claim:{dep}", cid, "depends_on",
                             "断言依赖更早的断言。", display="detail",
                             visible=False)

    for rel in atlas.relations:
        target = rel.target or rel.source
        rid = f"related:{target}"
        add_node(rid, target, "related", target,
                 layer=5, answer_role="comparison",
                 graph_role="related", visible=True,
                 question_types=ANSWER_LAYER_META["connections"]["question_types"])
        add_edge(layer_nodes["connections"], rid, "relates_to",
                 "关联概念用于比较、区分和延伸回答。", display="support",
                 visible=True)
        for ref in rel.source_refs:
            add_edge(f"source:{ref}", rid, "supports",
                     "关联概念关系有来源依据。", display="detail",
                     visible=False)

    def dedupe(items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in items:
            item = str(item or "").strip()
            if item and item not in seen:
                out.append(item)
                seen.add(item)
        return out

    def route_step(key: str) -> dict:
        info = LAYER_BY_KEY.get(key, {})
        meta = ANSWER_LAYER_META.get(key, {})
        sec = section_by_key.get(key)
        claims = list(sec.claims if sec else [])
        source_refs = list(sec.source_refs if sec else [])
        for claim in claims:
            source_refs.extend(claim.source_refs or [])
        claim_items = [
            {
                "id": claim.id,
                "text": claim.text,
                "role": claim.role or meta.get("answer_role", ""),
                "source_refs": list(claim.source_refs or []),
            }
            for claim in claims[:3]
        ]
        evidence_node_ids = []
        if sec:
            evidence_node_ids.append(f"section:{key or sec.title}")
        evidence_node_ids.extend(f"claim:{c.id}" for c in claims if c.id)
        return {
            "node_id": layer_nodes.get(key, ""),
            "layer": info.get("layer", layer_index_for(key, -1)),
            "layer_key": key,
            "section_key": key,
            "section_title": sec.title if sec else info.get("zh", key),
            "band": info.get("band", "current"),
            "role": meta.get("answer_role", ""),
            "prompt": meta.get("prompt", ""),
            "source_refs": dedupe(source_refs),
            "source_count": len(dedupe(source_refs)),
            "claim_count": len(claims),
            "block_count": len(sec.blocks if sec else []),
            "claims": claim_items,
            "evidence_node_ids": dedupe(evidence_node_ids),
            "coverage": "ready" if (claims or source_refs) else "needs_evidence",
        }

    routes = []
    for name, keys in ANSWER_ROUTES.items():
        meta = ANSWER_ROUTE_META.get(name, {})
        steps = [route_step(k) for k in keys if k in layer_nodes]
        routes.append({
            "question_type": name,
            "label_zh": meta.get("zh", name),
            "label_en": meta.get("en", name),
            "goal_zh": meta.get("zh_goal", ""),
            "goal_en": meta.get("en_goal", ""),
            "nodes": [step["node_id"] for step in steps if step.get("node_id")],
            "layers": [step["layer"] for step in steps],
            "steps": steps,
        })

    return {
        "nodes": list(nodes.values()),
        "edges": edges,
        "layers": [
            {**item, **ANSWER_LAYER_META[item["key"]], "node_id": layer_nodes[item["key"]]}
            for item in CONCEPT_LAYERS
        ],
        "answer_logic": {
            "entry": question_id,
            "output": answer_id,
            "routes": routes,
        },
        "visual_policy": {
            "visible_nodes": "node.visible !== false",
            "visible_edges": "edge.visible !== false",
            "detail_edges": "kept for node detail and evidence tracing",
        },
    }


def _layer_section(key: str, en: bool, blocks: list[str], claim_text: str,
                   role: str, refs: list[str]) -> ConceptSection:
    info = LAYER_BY_KEY[key]
    return ConceptSection(
        key=key, title=info["en"] if en else info["zh"], layer=info["layer"],
        blocks=blocks,
        claims=[_claim(f"claim_{key}_1", claim_text, refs, role)],
        source_refs=refs)


def _deterministic_atlas(topic: str, lang: str | None = None,
                         anchors: list[ConceptAnchor] | None = None) -> ConceptAtlas:
    en = (lang or ui_lang()) == "en"
    anchors = anchors or resolve_concept_anchors(topic)
    refs = [a.id for a in anchors if a.id]
    names = [a.name or a.id for a in anchors if (a.name or a.id)]
    if en:
        name_list = ", ".join(names[:4]) or "its prerequisite concepts"
        sections = [
            _layer_section("source_concepts", en,
                           [f"Before defining **{topic}**, collect the concepts it is built on: {name_list}. "
                            "These are the definitions, theorems and knowledge-base entries the rest depends on."],
                           f"{topic} is grounded in the listed source concepts, not introduced from nothing.",
                           "consequence", refs),
            _layer_section("source_properties", en,
                           ["Recall the key properties, applicable conditions, counterexamples and boundaries of "
                            "those source concepts — these constrain everything that follows."],
                           "Each source concept carries conditions and counterexamples that limit how it may be used.",
                           "property", refs),
            _layer_section("definition_environment", en,
                           [f"Fix the environment in which **{topic}** lives: the ambient objects, structures and "
                            "assumptions it needs before the definition even makes sense."],
                           f"{topic} is only well-posed once its environment and assumptions are pinned down.",
                           "consequence", refs),
            _layer_section("definition", en,
                           [f"State **{topic}** formally: its components and the exact conditions of the definition."],
                           f"{topic} must be read through its defining clauses, not an informal paraphrase.",
                           "definition", refs),
            _layer_section("properties", en,
                           ["Derive the basic properties, operational tests and equivalent statements that follow "
                            "directly from the definition."],
                           "Every property is a consequence of the definition and should trace back to it.",
                           "property", refs),
            _layer_section("connections", en,
                           [f"Place **{topic}** among neighboring concepts: what it generalizes, specializes, or is "
                            "easily confused with."],
                           "Relations to other concepts sharpen the boundary of this one.",
                           "consequence", refs),
            _layer_section("examples", en,
                           ["Test the definition against examples, non-examples and common mistakes."],
                           "One example you can build and one non-example you can rule out confirm real understanding.",
                           "example", refs),
        ]
        title, summary = f"Learning {topic}", f"A traceable, layered concept atlas for {topic}."
    else:
        name_list = "、".join(names[:4]) or "它的前置概念"
        sections = [
            _layer_section("source_concepts", en,
                           [f"在定义 **{topic}** 之前,先收集它赖以建立的概念:{name_list}。"
                            "这些是后续推理依赖的定义、定理与知识点库条目。"],
                           f"{topic} 建立在上述溯源概念之上,而不是凭空给出。",
                           "consequence", refs),
            _layer_section("source_properties", en,
                           ["回顾这些溯源概念的关键性质、适用条件、反例与边界 —— 它们约束了后面所有结论。"],
                           "每个溯源概念都带着条件和反例,限定了它能被如何使用。",
                           "property", refs),
            _layer_section("definition_environment", en,
                           [f"先固定 **{topic}** 所在的环境:它需要哪些对象、结构和假设,定义才有意义。"],
                           f"只有把环境和假设确定下来,{topic} 才是良定义的。",
                           "consequence", refs),
            _layer_section("definition", en,
                           [f"正式给出 **{topic}**:它的组成部分,以及定义中精确的条件。"],
                           f"{topic} 要通过它的定义条件来理解,而不是靠不严谨的转述。",
                           "definition", refs),
            _layer_section("properties", en,
                           ["由定义直接推出基本性质、可操作的判断方法与等价表述。"],
                           "每条性质都是定义的推论,都应能追溯回定义。",
                           "property", refs),
            _layer_section("connections", en,
                           [f"把 **{topic}** 放进相邻概念中:它推广了什么、特化了什么、又容易和谁混淆。"],
                           "与其它概念的关系能让当前概念的边界更清晰。",
                           "consequence", refs),
            _layer_section("examples", en,
                           ["用例子、非例与常见错误检验对定义的理解。"],
                           "能造出一个例子、能排除一个非例,才算真正理解了概念。",
                           "example", refs),
        ]
        title, summary = f"学习:{topic}", f"{topic} 的可追溯分层概念图册。"
    atlas = ConceptAtlas(
        id=new_id("concept"), topic=topic, title=title, summary=summary,
        prerequisites=[], sections=sections,
        practice=[{"question": f"请指出 {topic} 的一个关键定义条件。",
                   "hint": "先看知识出发点,再看关键断言。",
                   "answer": "", "source_refs": refs}],
        generated_by="deterministic", anchors=anchors,
        relations=[ConceptRelation(source=topic, target=a.name, relation="depends_on",
                                   explanation="概念讲解依赖这个知识出发点。",
                                   source_refs=[a.id]) for a in anchors[:4]],
    )
    atlas.trace = build_concept_trace(atlas)
    atlas.concept_graph = build_concept_graph(atlas)
    return atlas


def _concept_payload(topic: str, anchors: list[ConceptAnchor]) -> dict:
    return {
        "topic": topic,
        "available_anchors": [_anchor_dict(a) for a in anchors],
        "instruction": "优先使用 available_anchors;关键 claim 必须通过 source_refs 引用 anchor。",
    }


def _atlas_from_data(data: dict | list, topic: str, anchors: list[ConceptAnchor],
                     lang: str | None, generated_by: str) -> ConceptAtlas:
    if not isinstance(data, dict):
        return _deterministic_atlas(topic, lang, anchors)
    atlas = ConceptAtlas.from_dict({**data, "id": new_id("concept"), "topic": topic,
                                    "generated_by": generated_by})
    known = {a.id for a in atlas.anchors}
    for a in anchors:
        if a.id not in known:
            atlas.anchors.append(a)
    if not atlas.sections:
        return _deterministic_atlas(topic, lang, anchors)
    _normalize_layers(atlas, lang)
    atlas.trace = build_concept_trace(atlas)
    atlas.concept_graph = build_concept_graph(atlas)
    return atlas


def _normalize_layers(atlas: ConceptAtlas, lang: str | None) -> None:
    """把任意来源的 sections 规整到 0-6 层:统一 key、补全 layer 与标题,并按层排序。"""
    en = (lang or ui_lang()) == "en"
    next_free = len(CONCEPT_LAYERS)
    for sec in atlas.sections:
        sec.key = canonical_layer_key(sec.key)
        info = LAYER_BY_KEY.get(sec.key)
        if info:
            sec.layer = info["layer"]
            if not (sec.title or "").strip():
                sec.title = info["en"] if en else info["zh"]
        elif sec.layer is None or sec.layer < 0:
            sec.layer = next_free
            next_free += 1
    atlas.sections.sort(key=lambda s: (s.layer if isinstance(s.layer, int) and s.layer >= 0
                                       else next_free))


def build_concept_atlas(topic: str, lang: str | None = None,
                        client: LLMClient | None = None) -> ConceptAtlas:
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("缺少要学习的概念")
    anchors = resolve_concept_anchors(topic)
    client = client or LLMClient()
    if not client.configured:
        return _deterministic_atlas(topic, lang, anchors)
    system = ATLAS_SYSTEM_EN if (lang or ui_lang()) == "en" else ATLAS_SYSTEM_ZH
    try:
        data = client.complete_json(
            system, json.dumps(_concept_payload(topic, anchors), ensure_ascii=False),
            heavy=False, max_tokens=5200)
    except (ValueError, RuntimeError, LLMNotConfigured):
        return _deterministic_atlas(topic, lang, anchors)
    return _atlas_from_data(data, topic, anchors, lang, "llm")


def iter_build_concept_atlas(topic: str, lang: str | None = None,
                             client: LLMClient | None = None):
    """Stream atlas planning bytes, then yield ('atlas', ConceptAtlas)."""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("缺少要学习的概念")
    anchors = resolve_concept_anchors(topic)
    client = client or LLMClient()
    en = (lang or ui_lang()) == "en"
    yield ("thinking", (f"resolved {len(anchors)} knowledge anchor(s) for {topic}\n" if en
                        else f"已为 {topic} 解析出 {len(anchors)} 个知识出发点\n"))
    if not client.configured:
        for line in (
            ("organizing prerequisites and learning environment\n" if en else "正在组织前置知识、学习环境与假设\n"),
            ("building traceable concept sections\n" if en else "正在生成可追溯的概念章节\n"),
            ("linking claims back to anchors\n" if en else "正在把关键断言连接回知识出发点\n"),
        ):
            yield ("thinking", line)
        yield ("atlas", _deterministic_atlas(topic, lang, anchors))
        return

    system = ATLAS_SYSTEM_EN if en else ATLAS_SYSTEM_ZH
    user = json.dumps(_concept_payload(topic, anchors), ensure_ascii=False)
    messages = [
        {"role": "system", "content": system + "\n\n只输出一个合法 JSON,不要 markdown 围栏,不要解释文字。"},
        {"role": "user", "content": user},
    ]
    buf: list[str] = []
    try:
        for piece in client.chat_stream(messages, heavy=False, temperature=0.2, max_tokens=5200):
            if piece:
                buf.append(piece)
                yield ("thinking", piece)
        data = extract_json("".join(buf))
        yield ("atlas", _atlas_from_data(data, topic, anchors, lang, "llm"))
        return
    except (ValueError, RuntimeError, LLMNotConfigured):
        if buf:
            yield ("thinking", ("\nstreamed JSON was incomplete; repairing once...\n" if en
                                else "\n流式 JSON 不完整，正在做一次结构修复...\n"))
            try:
                data = client.complete_json(system, user, heavy=False, max_tokens=5200)
                yield ("atlas", _atlas_from_data(data, topic, anchors, lang, "llm_repaired"))
                return
            except (ValueError, RuntimeError, LLMNotConfigured):
                pass
        yield ("thinking", ("concept atlas generation fell back to deterministic mode\n" if en
                            else "概念图册生成失败，已切换为确定性概念图册\n"))
        yield ("atlas", _deterministic_atlas(topic, lang, anchors))


def validate_concept_atlas(atlas: ConceptAtlas) -> dict:
    errors, warnings = [], []
    if not atlas.topic.strip():
        errors.append({"code": "concept.empty_topic", "message": "缺少 topic"})
    anchor_ids = {a.id for a in atlas.anchors if a.id}
    if not anchor_ids:
        warnings.append({"code": "concept.no_anchors", "message": "没有知识出发点 anchors"})
    graph = atlas.concept_graph or {}
    nodes = graph.get("nodes", []) if isinstance(graph, dict) else []
    edges = graph.get("edges", []) if isinstance(graph, dict) else []
    kinds = {n.get("kind") for n in nodes if isinstance(n, dict)}
    if not nodes or not edges:
        errors.append({"code": "concept.empty_graph", "message": "缺少概念图谱 nodes/edges"})
    if "topic" not in kinds:
        errors.append({"code": "concept.graph_no_topic", "message": "概念图谱缺少中心概念节点"})
    if "source" not in kinds:
        errors.append({"code": "concept.graph_no_sources", "message": "概念图谱缺少溯源概念节点"})
    if not ({"related", "section", "claim"} & kinds):
        warnings.append({"code": "concept.graph_few_related",
                         "message": "概念图谱缺少关联概念/章节/断言节点"})
    section_keys = {s.key for s in atlas.sections if s.key}
    missing = sorted(REQUIRED_SECTION_KEYS - section_keys)
    if missing:
        warnings.append({"code": "concept.missing_sections",
                         "message": f"缺少概念学习常用模块: {missing}"})
    for sec in atlas.sections:
        for ref in sec.source_refs:
            if ref not in anchor_ids:
                warnings.append({"code": "concept.section_dangling_source",
                                 "message": f"section {sec.key} 引用了未知来源 {ref}"})
        if not sec.claims:
            warnings.append({"code": "concept.section_no_claims",
                             "message": f"section {sec.key} 没有 claims"})
        for claim in sec.claims:
            if not claim.source_refs:
                warnings.append({"code": "concept.claim_no_source",
                                 "message": f"claim {claim.id or claim.text[:20]} 没有 source_refs"})
            for ref in claim.source_refs:
                if ref not in anchor_ids:
                    warnings.append({"code": "concept.claim_dangling_source",
                                     "message": f"claim {claim.id} 引用了未知来源 {ref}"})
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def build_concept_trace(atlas: ConceptAtlas) -> dict:
    trace = {"anchors": [], "section_refs": [], "claim_refs": []}
    for a in atlas.anchors:
        trace["anchors"].append({
            "id": a.id, "kind": a.kind, "name": a.name,
            "source": a.source, "depends_on": a.depends_on,
        })
    for sec in atlas.sections:
        for ref in sec.source_refs:
            trace["section_refs"].append({"section": sec.key, "source_ref": ref})
        for claim in sec.claims:
            for ref in claim.source_refs:
                trace["claim_refs"].append({
                    "section": sec.key, "claim_id": claim.id,
                    "claim": claim.text, "source_ref": ref,
                })
    return trace


def _source_line(refs: list[str], en: bool) -> str:
    refs = [r for r in refs if r]
    if not refs:
        return ""
    return f"\n> {'Sources' if en else '依据'}: " + ", ".join(f"`{r}`" for r in refs) + "\n"


def render_concept_markdown(atlas: ConceptAtlas, lang: str | None = None,
                            mode: str = "learn") -> str:
    en = (lang or ui_lang()) == "en"
    out = [f"## {atlas.title or atlas.topic}\n\n"]
    if atlas.summary:
        out.append(f"**{'Short answer' if en and mode == 'question' else '一句话回答' if mode == 'question' else '概览'}:** {atlas.summary}\n\n")
    if atlas.anchors:
        out.append("### Knowledge Starting Points\n" if en else "### 知识出发点\n")
        for a in atlas.anchors:
            out.append(f"- `{a.id}` **{a.name}**")
            if a.statement_latex:
                out.append(f": ${a.statement_latex}$")
            if a.explanation:
                out.append(f" — {a.explanation[:160]}")
            if a.source == "generated":
                out.append(" (unverified local anchor)" if en else " （未验证的本地生成锚点）")
            out.append("\n")
        out.append("\n")
    if atlas.prerequisites and mode != "question":
        out.append("### Prerequisites\n" if en else "### 先要知道什么？\n")
        out.extend(f"- {x}\n" for x in atlas.prerequisites)
        out.append("\n")
    for i, sec in enumerate(atlas.sections, 1):
        if not sec.title and not sec.blocks:
            continue
        layer = sec.layer if isinstance(sec.layer, int) and sec.layer >= 0 else layer_index_for(sec.key, i - 1)
        head = (f"Layer {layer} · {sec.title or _layer_title(sec.key, en)}" if en
                else f"第 {layer} 层 · {sec.title or _layer_title(sec.key, en)}")
        out.append(f"### {head}\n")
        for block in sec.blocks:
            out.append(f"{block}\n\n")
        if sec.claims:
            out.append("**Key claims**\n" if en else "**关键断言**\n")
            for c in sec.claims:
                out.append(f"- {c.text}")
                if c.latex:
                    out.append(f"  ${c.latex}$")
                if c.source_refs:
                    out.append(f"  ({'from' if en else '来源'}: "
                               + ", ".join(f"`{r}`" for r in c.source_refs) + ")")
                out.append("\n")
            out.append("\n")
        src = _source_line(sec.source_refs, en)
        if src:
            out.append(src + "\n")
    if atlas.relations and mode != "question":
        out.append("### Concept Relations\n" if en else "### 概念关系图\n")
        for r in atlas.relations:
            out.append(f"- **{r.source}** --{r.relation}--> **{r.target}**: {r.explanation}")
            if r.source_refs:
                out.append(" (" + ("Sources: " if en else "依据: ")
                           + ", ".join(f"`{x}`" for x in r.source_refs) + ")")
            out.append("\n")
        out.append("\n")
    if atlas.practice and mode != "question":
        out.append("### Practice\n" if en else "### 小练习\n")
        for idx, item in enumerate(atlas.practice, 1):
            q = item.get("question", "") if isinstance(item, dict) else str(item)
            hint = item.get("hint", "") if isinstance(item, dict) else ""
            answer = item.get("answer", "") if isinstance(item, dict) else ""
            refs = item.get("source_refs", []) if isinstance(item, dict) else []
            out.append(f"{idx}. {q}\n")
            if refs:
                out.append(f"   - {'Sources' if en else '依据'}: "
                           + ", ".join(f"`{r}`" for r in refs) + "\n")
            if hint:
                out.append(f"   - {'Hint' if en else '提示'}: {hint}\n")
            if answer:
                out.append(f"   - {'Answer' if en else '参考'}: {answer}\n")
        out.append("\n")
    return "".join(out).strip()


def stream_concept_learning(topic: str, lang: str | None = None, mode: str = "learn"):
    """Yield tool-style events for traceable concept learning."""
    en = (lang or ui_lang()) == "en"
    yield {"type": "tool_call", "name": "parse_concept",
           "label": "Parse concept topic" if en else "解析学习主题"}
    yield {"type": "tool_result", "name": "parse_concept", "summary": topic}
    yield {"type": "tool_call", "name": "concept_atlas",
           "label": "Build traceable concept atlas" if en else "生成可追溯概念图册"}
    atlas = None
    for kind, payload in iter_build_concept_atlas(topic, lang=lang):
        if kind == "thinking":
            yield {"type": "thinking", "stage": "concept", "content": payload}
        elif kind == "atlas":
            atlas = payload
    if atlas is None:
        atlas = build_concept_atlas(topic, lang=lang)
    validation = validate_concept_atlas(atlas)
    trace = build_concept_trace(atlas)
    atlas.trace = trace
    atlas.concept_graph = build_concept_graph(atlas)
    for idx, sec in enumerate(atlas.sections, 1):
        yield {"type": "concept_section",
               "section": {"index": idx, "key": sec.key, "title": sec.title,
                           "layer": sec.layer, "source_refs": sec.source_refs,
                           "claims": [c.to_dict() for c in sec.claims]}}
    yield {"type": "tool_result", "name": "concept_atlas",
           "summary": atlas.summary or atlas.title, "validation": validation}
    yield {"type": "tool_call", "name": "sync_knowledge",
           "label": "Sync knowledge points to library" if en else "联动知识点库"}
    try:
        written = persist_concept_knowledge(atlas)
    except Exception:  # noqa: BLE001
        written = []
    yield {"type": "tool_result", "name": "sync_knowledge",
           "summary": (f"{len(written)} knowledge point(s) synced" if en
                       else f"已联动 {len(written)} 个知识点"),
           "knowledge": written}
    yield {"type": "concept_done", "atlas": atlas.to_dict(),
           "trace": trace, "validation": validation}
    yield {"type": "tool_call", "name": "compose_concept",
           "label": "Compose concept explanation" if en else "生成概念讲解"}
    markdown = render_concept_markdown(atlas, lang=lang, mode=mode)
    for line in markdown.splitlines(keepends=True):
        yield {"type": "token", "content": line}
    yield {"type": "tool_result", "name": "compose_concept",
           "summary": "Concept lesson generated" if en else "概念讲解已生成",
           "markdown": markdown, "atlas": json.dumps(atlas.to_dict(), ensure_ascii=False)}
