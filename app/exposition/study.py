"""学生端学习视图(Study View)。

把已校验的 ProofGraph 投影成面向学生的三件套数据:

- ``numbering``    稳定节点编号(按 layer 从上到下、同层从左到右),重渲染不变。
- ``layers``       图谱逻辑层(topo 深度)分组,供图谱分层带与节点列表共用编号。
- ``statement_blocks`` 题干可点击节点块(目标 / 条件 / 定义),与图谱节点共用 ``node_id``。
- ``layered_answer``   分层答案:图谱有几层,答案就分几大步(由上层节点 → 推出本层节点)。

纯图算法、确定性,demo 模式与 LLM 模式都能用。验证/追溯等"裁判"信息不在此层,
学生端默认隐藏。
"""
from __future__ import annotations

from app.core.config import lang as _ui_lang
from app.ir import ProofGraph, ProofNode

# 题干块分类:node_type -> (category, (中文标签, 英文标签))。其余类型不进入题干块。
_BLOCK_CATEGORY: dict[str, tuple[str, tuple[str, str]]] = {
    "goal": ("goal", ("求证 · 目标", "Prove · Goal")),
    "setup": ("setup", ("条件 · 设定", "Condition · Setup")),
    "object": ("setup", ("对象", "Object")),
    "definition": ("definition", ("定义", "Definition")),
}


def stable_numbering(graph: ProofGraph):
    """返回 (numbering, depths, ordered_nodes)。

    编号规则(稳定):先按 topo 层(layer)从上到下,同层内 goal 优先,
    再按 context_id、id 排序 —— 与前端分层布局的左右顺序一致,重渲染保持不变。
    """
    depths = graph.topo_depths()

    def key(n: ProofNode):
        return (depths.get(n.id, 0), 0 if n.node_type == "goal" else 1,
                n.context_id or "", n.id)

    ordered = sorted(graph.nodes, key=key)
    numbering = {n.id: i + 1 for i, n in enumerate(ordered)}
    return numbering, depths, ordered


def _layer_title(idx: int, total: int, nodes: list[ProofNode]) -> str:
    types = {n.node_type for n in nodes}
    en = _ui_lang() == "en"
    if types == {"goal"}:
        return "Goal layer · Answer the question" if en else "目标层 · 回答原题所求"
    if idx == 0 or (types & {"goal", "setup", "definition"} and idx <= 1):
        return "Setup layer · Establish the problem" if en else "题设层 · 建立问题环境"
    if idx == total - 1 or "conclusion" in types:
        return "Conclusion layer · Answer the original problem" if en else "结论层 · 回到原题作答"
    return f"Reasoning layer {idx} · derived from above" if en else f"推理层 {idx} · 由上层推出本层"


def _node_brief(graph: ProofGraph, n: ProofNode, numbering: dict[str, int]) -> dict:
    return {
        "node_id": n.id,
        "number": numbering[n.id],
        "node_type": n.node_type,
        "title": n.title,
        "natural": n.statement_natural or "",
        "latex": n.statement_latex or "",
    }


def build_layers(graph: ProofGraph, numbering, depths, ordered) -> list[dict]:
    buckets: dict[int, list[ProofNode]] = {}
    for n in ordered:
        buckets.setdefault(depths.get(n.id, 0), []).append(n)
    keys = sorted(buckets)
    layers = []
    for idx, d in enumerate(keys):
        nodes = buckets[d]
        layers.append({
            "index": idx,
            "depth": d,
            "title": _layer_title(idx, len(keys), nodes),
            "node_ids": [n.id for n in nodes],
            "numbers": [numbering[n.id] for n in nodes],
            "nodes": [_node_brief(graph, n, numbering) for n in nodes],
        })
    return layers


def build_statement_blocks(graph: ProofGraph, numbering, depths) -> list[dict]:
    """从早期层的 goal / setup / definition / object 节点抽取题干可点击块。"""
    blocks = []
    for n in sorted(graph.nodes, key=lambda x: (depths.get(x.id, 0), numbering[x.id])):
        cat = _BLOCK_CATEGORY.get(n.node_type)
        if not cat:
            continue
        # 只取靠前的"题设"节点;过深的同类型节点是推导产物,不算原始题干。
        if depths.get(n.id, 0) > 1 and n.node_type != "goal":
            continue
        category, labels = cat
        label = labels[1] if _ui_lang() == "en" else labels[0]
        blocks.append({
            "id": f"span_{n.id}",          # source_span_id,与图谱节点共用引用
            "node_id": n.id,
            "number": numbering[n.id],
            "category": category,
            "label": label,
            "text": n.statement_natural or n.statement_latex or n.title,
            "latex": n.statement_latex or "",
            "title": n.title,
        })
    # goal 块排到最后(待证结论),其余按编号
    blocks.sort(key=lambda b: (0 if b["category"] != "goal" else 1, b["number"]))
    return blocks


def build_layered_answer(graph: ProofGraph, numbering, layers) -> list[dict]:
    """图谱有几层,答案就分几大步:由上层节点 → 推出本层节点 + 自然语言。"""
    steps = []
    for layer in layers:
        node_ids = set(layer["node_ids"])
        from_numbers = sorted({
            numbering[e.source_id]
            for nid in node_ids
            for e in graph.in_edges(nid)
            if e.source_id not in node_ids and e.source_id in numbering
        })
        to_numbers = layer["numbers"]
        naturals = [nb for nb in layer["nodes"]]
        steps.append({
            "step": layer["index"] + 1,
            "layer_index": layer["index"],
            "title": layer["title"],
            "from_numbers": from_numbers,
            "to_numbers": to_numbers,
            "node_ids": layer["node_ids"],
            "nodes": naturals,
        })
    return steps


def build_study_view(graph: ProofGraph) -> dict:
    numbering, depths, ordered = stable_numbering(graph)
    layers = build_layers(graph, numbering, depths, ordered)
    return {
        "graph_id": graph.id,
        "title": graph.title,
        "numbering": numbering,
        "layers": layers,
        "statement_blocks": build_statement_blocks(graph, numbering, depths),
        "layered_answer": build_layered_answer(graph, numbering, layers),
    }
