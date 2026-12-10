"""Explainable idea scoring (heuristic until the YouTube research provider is
wired). Every factor is shown with its reason — no black-box 'AI score'.
Scores are *priors for ranking*, never presented as audience predictions.
"""
from __future__ import annotations

import re

EVERGREEN_HINTS = ["how", "why", "history", "beginners", "mistakes", "guide", "explained", "science", "origin"]
SATURATED_HINTS = ["reaction", "tier list", "top 10", "vs"]
QUESTION_HINTS = ["why", "how", "what", "can", "should"]


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def score_idea(topic: str, niche: str, target_minutes: float = 10.0) -> dict:
    t = topic.lower()
    niche_words = _words(niche)
    topic_words = _words(topic)
    overlap = len(niche_words & topic_words)

    relevance = min(30, 10 + overlap * 8) if niche_words else 15
    demand = 12
    if any(h in t for h in QUESTION_HINTS):
        demand += 8  # question phrasing maps to search intent
    if len(topic_words) >= 4:
        demand += 5  # specific > generic
    evergreen = 14 if any(h in t for h in EVERGREEN_HINTS) else 8
    competition_risk = 10 if any(h in t for h in SATURATED_HINTS) else 4
    # production difficulty: long-form factual topics cost more scenes/research
    difficulty = min(15, 5 + target_minutes * 0.8)
    if any(w in t for w in ("history", "science", "origin")):
        difficulty += 3  # needs sourcing/fact-check care

    total = relevance + demand + evergreen - competition_risk - difficulty + 25
    total = round(max(0, min(100, total)), 1)
    return {
        "topic": topic,
        "score": total,
        "verdict": "proceed" if total >= 55 else "weak — needs stronger angle",
        "breakdown": {
            "channel_relevance": relevance,
            "search_intent_proxy": demand,
            "evergreen_potential": evergreen,
            "competition_risk": -competition_risk,
            "production_difficulty": -round(difficulty, 1),
            "base": 25,
        },
        "evidence_note": "Heuristic prior from phrasing/niche fit only. Replace with YouTube Data API "
                         "competitor observations once a research provider is connected; never treat as a view prediction.",
    }


def rank_ideas(topics: list[str], niche: str, target_minutes: float = 10.0) -> list[dict]:
    scored = [score_idea(t, niche, target_minutes) for t in topics]
    return sorted(scored, key=lambda s: s["score"], reverse=True)
