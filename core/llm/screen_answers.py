"""Interpret a single reply, returning None when numbered options are needed."""

import json

from core.llm.client import LLMClient
from core.llm.prompts import screen_answer_prompt


def understand_answer(
    client: LLMClient,
    question: str,
    scale: dict[int, str],
    reply: str,
    *,
    trace_id: str,
) -> int | None:
    options = tuple(f"{number} {label}" for number, label in scale.items())
    response = client.complete(
        screen_answer_prompt(question, options, reply), fallback="", trace_id=trace_id
    )
    if response.used_fallback:
        return None
    try:
        data = json.loads(response.text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("confidence") != "high":
        return None
    answer = data.get("answer")
    evidence = data.get("evidence")
    if (
        type(answer) is int
        and answer in scale
        and isinstance(evidence, str)
        and evidence.strip()
        and evidence in reply
    ):
        return answer
    return None
