"""Run a wellbeing check-in from standard input."""

from datetime import UTC, datetime
from uuid import uuid4

from agents.wellbeing_checkin.agent import WellbeingCheckin
from core.llm import get_client
from core.rules.screens import load_screen_rules


def main() -> None:
    result = WellbeingCheckin(load_screen_rules(), get_client()).run(
        lambda prompt: input(f"{prompt}\n> "),
        elder_id="demo",
        trace_id=str(uuid4()),
        checked_at=datetime.now(UTC),
    )
    print(f"Triage:     {result.triage.value.upper()}")
    for reason in result.reasons:
        print(f"Reasons:    {reason}")
    print(f"To elder:   {result.message_for_elder}")
    if result.message_for_caregiver:
        print(f"To carer:   {result.message_for_caregiver}")


if __name__ == "__main__":
    main()
