"""Concept learning IR used by the concept atlas workflow."""
from __future__ import annotations

from dataclasses import dataclass, field

from .base import IRModel, ir_list


@dataclass
class ConceptAnchor(IRModel):
    """A traceable starting point for concept learning."""
    id: str = ""
    kind: str = ""
    name: str = ""
    statement_latex: str = ""
    explanation: str = ""
    source: str = ""
    confidence: float = 1.0
    depends_on: list = field(default_factory=list)
    examples: list = field(default_factory=list)
    non_examples: list = field(default_factory=list)


@dataclass
class ConceptClaim(IRModel):
    """A key claim in a concept explanation."""
    id: str = ""
    text: str = ""
    latex: str = ""
    source_refs: list = field(default_factory=list)
    depends_on: list = field(default_factory=list)
    role: str = ""


@dataclass
class ConceptSection(IRModel):
    key: str = ""
    title: str = ""
    layer: int = -1
    blocks: list = field(default_factory=list)
    claims: list = ir_list(ConceptClaim)
    source_refs: list = field(default_factory=list)
    depends_on: list = field(default_factory=list)


@dataclass
class ConceptRelation(IRModel):
    source: str = ""
    target: str = ""
    relation: str = ""
    explanation: str = ""
    source_refs: list = field(default_factory=list)


@dataclass
class ConceptAtlas(IRModel):
    id: str = ""
    topic: str = ""
    title: str = ""
    summary: str = ""
    prerequisites: list = field(default_factory=list)
    sections: list = ir_list(ConceptSection)
    practice: list = field(default_factory=list)
    generated_by: str = "deterministic"
    anchors: list = ir_list(ConceptAnchor)
    relations: list = ir_list(ConceptRelation)
    trace: dict = field(default_factory=dict)
    concept_graph: dict = field(default_factory=dict)
