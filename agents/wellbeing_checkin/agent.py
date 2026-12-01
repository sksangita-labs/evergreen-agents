"""Ask the wellbeing questions and report the deterministic screen result."""

from collections.abc import Callable
from datetime import datetime

from core.contracts import AgentResult, Triage, to_utc
from core.llm import LLMClient
from core.llm.screen_answers import understand_answer
from core.rules.screens import LONELINESS_SCALE, MOOD_SCALE, ScreenRules, score_screens

MOOD_QUESTIONS = (
    "Over the last two weeks, how often have you had little interest or pleasure in doing things?",
    "Over the last two weeks, how often have you felt down or hopeless?",
)
LONELINESS_QUESTIONS = (
    "How often do you feel that you lack companionship?",
    "How often do you feel left out?",
    "How often do you feel isolated from others?",
)
THANK_YOU = "Thank you for sharing."
AMBER_MESSAGE = (
    f"{THANK_YOU} It might help to talk to someone you trust, or your doctor, "
    "about how you have been feeling."
)


class WellbeingCheckin:
    def __init__(self, rules: ScreenRules, llm: LLMClient) -> None:
        self._rules = rules
        self._llm = llm

    def run(
        self,
        ask: Callable[[str], str],
        *,
        elder_id: str,
        trace_id: str,
        checked_at: datetime,
    ) -> AgentResult:
        if datetime.utcoffset(checked_at) is None:
            raise ValueError("checked_at must have a timezone")
        utc_time = to_utc(checked_at)
        mood = [self._ask(ask, question, MOOD_SCALE, trace_id) for question in MOOD_QUESTIONS]
        loneliness = [
            self._ask(ask, question, LONELINESS_SCALE, trace_id)
            for question in LONELINESS_QUESTIONS
        ]
        decision = score_screens(self._rules, mood, loneliness)
        caregiver = None
        if decision.triage == Triage.AMBER:
            mood_text = _score_text(decision.signals.get("mood"), 6)
            loneliness_text = _score_text(decision.signals.get("loneliness"), 9)
            caregiver = (
                f"Wellbeing check-in at {utc_time:%Y-%m-%d %H:%M} UTC: "
                f"mood {mood_text}, loneliness {loneliness_text} (AMBER). "
                "A screen, not a diagnosis."
            )
        return AgentResult(
            agent="wellbeing_checkin",
            elder_id=elder_id,
            trace_id=trace_id,
            triage=decision.triage,
            reasons=decision.reasons,
            message_for_elder=AMBER_MESSAGE if caregiver else THANK_YOU,
            message_for_caregiver=caregiver,
            requires_escalation=decision.requires_escalation,
            rule_version=decision.rule_version,
            signals=decision.signals,
        )

    def _ask(
        self, ask: Callable[[str], str], question: str, scale: dict[int, str], trace_id: str
    ) -> int | None:
        try:
            reply = ask(question)
            answer = understand_answer(self._llm, question, scale, reply, trace_id=trace_id)
            if answer is not None:
                return answer
            options = "\n".join(f"{number}. {label}" for number, label in scale.items())
            selection = ask(f"Which option fits best?\n{options}").strip()
        except EOFError:
            return None
        return next((number for number in scale if selection == str(number)), None)


def _score_text(total: float | None, maximum: int) -> str:
    return "incomplete" if total is None else f"{total:g}/{maximum}"
