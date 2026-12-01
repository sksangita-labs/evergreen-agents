import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from agents.wellbeing_checkin.agent import (
    LONELINESS_QUESTIONS,
    MOOD_QUESTIONS,
    WellbeingCheckin,
)
from core.contracts import AgentResult, Triage
from core.llm import LLMClient
from core.rules.screens import load_screen_rules, score_screens


class ScriptedProvider:
    def __init__(self, outputs: Iterable[str | Exception]) -> None:
        self.outputs = iter(outputs)
        self.prompts: list[str] = []

    def complete(self, prompt: str, *, timeout: float) -> str:
        assert timeout > 0
        self.prompts.append(prompt)
        output = next(self.outputs)
        if isinstance(output, Exception):
            raise output
        return output


def interpreted(answer: int, evidence: str, confidence: str = "high") -> str:
    return json.dumps(dict(answer=answer, confidence=confidence, evidence=evidence))


def run_checkin(
    provider: ScriptedProvider,
    replies: Iterable[str],
    checked_at: datetime = datetime(2026, 12, 2, 10, 12, tzinfo=timezone(timedelta(hours=2))),
) -> tuple[AgentResult, list[str]]:
    prompts: list[str] = []
    inputs = iter(replies)

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return next(inputs)

    result = WellbeingCheckin(load_screen_rules(), LLMClient(provider)).run(
        ask, elder_id="synthetic-elder", trace_id="synthetic-trace", checked_at=checked_at
    )
    assert next(inputs, None) is None
    return result, prompts


def test_clear_checkin_result_prompt_messages_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    replies = ["Most days", "Almost daily", "Once in a while", "Here and there", "Rarely"]
    answers = [2, 3, 2, 2, 1]
    provider = ScriptedProvider(interpreted(a, r) for a, r in zip(answers, replies, strict=True))
    with caplog.at_level(logging.INFO):
        result, questions = run_checkin(provider, replies)
    assert isinstance(result, AgentResult)
    assert result.agent == "wellbeing_checkin"
    assert result.triage == Triage.AMBER
    assert result.reasons == ["mood screen 5 >= 3 (screen.mood_phq2 v1)"]
    assert result.signals == {"mood": 5, "loneliness": 5}
    assert result.rule_version == "screens@v1"
    assert not result.requires_escalation
    assert questions == [*MOOD_QUESTIONS, *LONELINESS_QUESTIONS]
    for index, prompt in enumerate(provider.prompts):
        assert questions[index] in prompt and replies[index] in prompt
        assert all(reply not in prompt for i, reply in enumerate(replies) if i != index)
        assert all(question not in prompt for i, question in enumerate(questions) if i != index)
        assert "synthetic-" not in prompt
    assert "talk to someone you trust, or your doctor" in result.message_for_elder
    assert result.message_for_caregiver == (
        "Wellbeing check-in at 2026-12-02 08:12 UTC: mood 5/6, loneliness 5/9 (AMBER). "
        "A screen, not a diagnosis."
    )
    assert len(caplog.records) == 5
    for record in caplog.records:
        assert list(record.args)[:2] == ["synthetic-trace", "ok"]
        assert len(record.args) == 3  # trace, outcome and latency only
        assert not any(reply in record.getMessage() for reply in replies)
        assert not any(word in record.getMessage() for word in ("answer", "mood", "loneliness"))
    assert_message_words(result)


def assert_message_words(result: AgentResult) -> None:
    for message in (result.message_for_elder, result.message_for_caregiver or ""):
        assert not any(word in message.lower() for word in ("depress", "disorder", "diagnosed"))


@pytest.mark.parametrize(
    "output",
    [
        "not JSON",
        interpreted(7, "Sometimes"),
        interpreted(0, "Sometimes", "low"),
        interpreted(0, "I'm fine"),
        '{"answer": true, "confidence": "high", "evidence": "Sometimes"}',
        interpreted(0, ""),
        TimeoutError("synthetic timeout"),
    ],
)
def test_unclear_uses_numbered_options(output: str | Exception) -> None:
    provider = ScriptedProvider([output, interpreted(0, "Never"), *[interpreted(1, "Rarely")] * 3])
    result, prompts = run_checkin(provider, ["Sometimes", "2", "Never", *["Rarely"] * 3])
    assert "0. Not at all" in prompts[1]
    assert "3. Nearly every day" in prompts[1]
    assert result.signals == {"mood": 2, "loneliness": 3}
    assert result.triage == Triage.GREEN
    assert not result.requires_escalation
    assert result.message_for_caregiver is None
    assert result.message_for_elder == "Thank you for sharing."
    assert_message_words(result)


def test_provider_down_and_invalid_number() -> None:
    provider = ScriptedProvider([RuntimeError("offline")] * 5)
    result, prompts = run_checkin(
        provider, [value for pick in ("7", "0", "1", "1", "1") for value in ("Reply", pick)]
    )
    assert len(provider.prompts) == 5
    assert sum("Which option fits best?" in prompt for prompt in prompts) == 5
    assert result.triage == Triage.AMBER
    assert result.reasons == ["mood screen incomplete"]
    assert result.signals == {"loneliness": 3}
    assert "mood incomplete" in (result.message_for_caregiver or "")
    assert not result.requires_escalation
    assert_message_words(result)


def test_naive_time_rejected() -> None:
    with pytest.raises(ValueError, match="timezone"):
        run_checkin(ScriptedProvider([]), [], datetime(2026, 12, 2, 8, 12))


@pytest.mark.parametrize(
    ("mood", "loneliness", "expected", "reasons"),
    [
        ([1, 1], [1, 2, 2], Triage.GREEN, []),
        ([1, 2], [1, 2, 2], Triage.AMBER, ["mood screen 3 >= 3 (screen.mood_phq2 v1)"]),
        (
            [1, 1],
            [2, 2, 2],
            Triage.AMBER,
            ["loneliness screen 6 >= 6 (screen.loneliness_ucla3 v1)"],
        ),
        (
            [1, 2],
            [1, None, 2],
            Triage.AMBER,
            ["mood screen 3 >= 3 (screen.mood_phq2 v1)", "loneliness screen incomplete"],
        ),
    ],
)
def test_screen_boundaries(
    mood: list[int | None], loneliness: list[int | None], expected: Triage, reasons: list[str]
) -> None:
    decision = score_screens(load_screen_rules(), mood, loneliness)
    assert decision.triage == expected
    assert decision.reasons == reasons
    assert not decision.requires_escalation


@pytest.mark.parametrize("screen", ["mood", "loneliness"])
@pytest.mark.parametrize("field", ["id", "version", "source"])
def test_screen_metadata_required(tmp_path: Path, screen: str, field: str) -> None:
    rules = load_screen_rules()
    assert rules.mood.source == "Kroenke, Spitzer and Williams (2003), Medical Care 41(11)"
    assert rules.loneliness.source == "Hughes et al. (2004), Research on Aging 26(6)"
    data = rules.model_dump()
    del data[screen][field]
    path = tmp_path / "screens.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValidationError, match=rf"{screen}\.{field}"):
        load_screen_rules(path)


def test_cli_stdin() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "agents.wellbeing_checkin"],
        input="Synthetic reply\n7\nreply\n0\nreply\n1\nreply\n1\nreply\n1\n",
        env={**os.environ, "LLM_PROVIDER": "fake"},
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    positions = [
        result.stdout.index(question) for question in (*MOOD_QUESTIONS, *LONELINESS_QUESTIONS)
    ]
    assert positions == sorted(positions)
    assert result.stdout.count("Which option fits best?") == 5
    assert "Triage:     AMBER" in result.stdout
    assert "mood screen incomplete" in result.stdout


def test_stalled_checkin_can_exit() -> None:
    script = """
from datetime import UTC, datetime
from threading import Event
from agents.wellbeing_checkin.agent import WellbeingCheckin
from core.llm import LLMClient
from core.rules.screens import load_screen_rules

class StalledProvider:
    def complete(self, prompt, *, timeout):
        Event().wait()

answers = iter(['reply', '0', 'reply', '0', 'reply', '1', 'reply', '1', 'reply', '1'])
result = WellbeingCheckin(load_screen_rules(), LLMClient(StalledProvider(), 0.02)).run(
    lambda _: next(answers), elder_id='demo', trace_id='demo', checked_at=datetime.now(UTC)
)
assert result.triage.value == 'green'
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=5)
