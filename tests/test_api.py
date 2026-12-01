import logging
from typing import Any

import pytest

from agents.health_sentinel import HealthSentinel
from agents.health_sentinel.api import handle, make_handler
from core.llm import FakeProvider, LLMClient
from core.rules.engine import load_rules

SENTINEL = HealthSentinel(load_rules(), LLMClient(FakeProvider()))


def _get(target: str, token: str | None = None, **headers: str) -> tuple[int, dict[str, Any]]:
    return handle("GET", target, headers, SENTINEL, token)


def test_red_blood_pressure_gives_the_cli_result() -> None:
    status, body = _get("/triage/bp?systolic=186&diastolic=104")
    assert status == 200
    assert body["triage"] == "red"
    assert body["requires_escalation"] is True
    assert body["rule_version"] == "thresholds@v2"
    assert "bp.crisis" in "; ".join(body["reasons"])
    assert body["message_for_caregiver"].startswith("BP 186/104 at ")
    assert body["message_for_caregiver"].endswith(" UTC (RED).")


def test_heart_rate_amber_and_green() -> None:
    assert _get("/triage/hr?bpm=128")[1]["triage"] == "amber"
    status, body = _get("/triage/hr?bpm=80")
    assert (status, body["triage"], body["message_for_caregiver"]) == (200, "green", None)


@pytest.mark.parametrize("target", ["/triage/hr?bpm=0", "/triage/hr?bpm=-5", "/triage/hr?bpm=nan",
                                    "/triage/bp?systolic=inf&diastolic=80"])
def test_invalid_reading_is_rejected_and_never_triaged(target: str) -> None:
    status, body = _get(target)
    assert status == 422
    assert "triage" not in body
    assert body["problems"]


@pytest.mark.parametrize("target", ["/triage/hr?bpm=fast", "/triage/hr", "/triage/hr?bpm=80&bpm=90",
                                    "/triage/hr?bpm=80&systolic=120", "/triage/bp?systolic=120"])
def test_bad_query_is_400(target: str) -> None:
    status, body = _get(target)
    assert status == 400
    assert "triage" not in body


@pytest.mark.parametrize("target", ["/", "/triage/glucose?mg=90", "/triage", "/triage/bp/x"])
def test_unknown_path_is_404(target: str) -> None:
    assert _get(target)[0] == 404


def test_post_is_not_allowed() -> None:
    assert handle("POST", "/triage/hr?bpm=80", {}, SENTINEL, None)[0] == 405


def test_token_is_required_when_set() -> None:
    assert _get("/triage/hr?bpm=80", token="s3cret")[0] == 401
    assert _get("/triage/hr?bpm=80", token="s3cret", Authorization="Bearer wrong")[0] == 401
    assert _get("/triage/hr?bpm=80", token="s3cret", Authorization="Bearer s3cret")[0] == 200
    assert _get("/triage/hr?bpm=80", token="s3cret", authorization="Bearer s3cret")[0] == 200


def test_health_needs_no_token() -> None:
    assert _get("/health", token="s3cret") == (200, {"status": "ok"})


def test_logs_have_the_path_but_never_the_values(caplog: pytest.LogCaptureFixture) -> None:
    handler_class = make_handler(SENTINEL, None)
    handler = handler_class.__new__(handler_class)
    handler.command, handler.path = "GET", "/triage/bp?systolic=186&diastolic=104"
    with caplog.at_level(logging.INFO, logger="agents.health_sentinel.api"):
        handler.log_message('"%s" %s %s', "GET /triage/bp?systolic=186&diastolic=104", "200", "-")
    assert "GET /triage/bp" in caplog.text
    assert "186" not in caplog.text and "104" not in caplog.text
