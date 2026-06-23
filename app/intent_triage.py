"""Message intent triage for chat / problem solving / concept learning."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable


Intent = str
SOLVE_PROBLEM: Intent = "solve_problem"
CONCEPT_LEARNING: Intent = "concept_learning"
CONCEPT_QUESTION: Intent = "concept_question"
CHAT: Intent = "chat"

LEARNING_PREFIX_RE = re.compile(
    r"^\s*(学习|学一下|讲讲|了解|learn|study)\s*[:：]\s*(?P<topic>.+?)\s*$",
    re.IGNORECASE,
)
CONCEPT_QUESTION_RE = re.compile(
    r"^\s*(什么是|何为|解释一下|讲一下|介绍一下|what\s+is|explain)\s*(?P<topic>.+?)\??\s*$",
    re.IGNORECASE,
)


@dataclass
class IntentResult:
    intent: Intent
    topic: str = ""
    confidence: float = 1.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "topic": self.topic,
            "confidence": self.confidence,
            "reason": self.reason,
        }


def explicit_learning_topic(text: str) -> str:
    m = LEARNING_PREFIX_RE.match(text or "")
    return (m.group("topic").strip() if m else "")


def concept_question_topic(text: str) -> str:
    m = CONCEPT_QUESTION_RE.match(text or "")
    if not m:
        return ""
    topic = m.group("topic").strip(" ：:，,。.?？")
    # 避免把完整证明/求解任务误当概念问答。
    bad = ("证明", "求证", "求解", "计算", "prove", "show that", "solve")
    return "" if any(x in topic.lower() for x in bad) else topic


def classify_intent_text(
    text: str,
    *,
    looks_like_problem: Callable[[str], bool],
    llm_is_problem: Callable[[str], bool],
) -> IntentResult:
    """Return a stable coarse intent while preserving the old solve-first behavior."""
    raw = (text or "").strip()
    topic = explicit_learning_topic(raw)
    if topic:
        return IntentResult(CONCEPT_LEARNING, topic, 1.0, "explicit learning prefix")

    topic = concept_question_topic(raw)
    if topic:
        return IntentResult(CONCEPT_QUESTION, topic, 0.9, "concept question pattern")

    if looks_like_problem(raw):
        return IntentResult(SOLVE_PROBLEM, confidence=0.95, reason="problem heuristic")

    if llm_is_problem(raw):
        return IntentResult(SOLVE_PROBLEM, confidence=0.7, reason="llm problem triage")

    return IntentResult(CHAT, confidence=0.8, reason="not a problem")
