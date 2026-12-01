"""Load and apply deterministic wellbeing screening rules."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.contracts import Triage

MOOD_SCALE = {
    0: "Not at all",
    1: "Several days",
    2: "More than half the days",
    3: "Nearly every day",
}
LONELINESS_SCALE = {1: "Hardly ever", 2: "Some of the time", 3: "Often"}


class ScreenRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    source: str = Field(min_length=1)
    cutoff: int = Field(strict=True)


class ScreenRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    version: str = Field(min_length=1)
    mood: ScreenRule
    loneliness: ScreenRule

    @model_validator(mode="after")
    def validate_cutoffs(self) -> "ScreenRules":
        if not 0 <= self.mood.cutoff <= 6 or not 3 <= self.loneliness.cutoff <= 9:
            raise ValueError("screen cutoff is outside its possible score range")
        return self


DEFAULT_RULES_PATH = Path(__file__).with_suffix(".yaml")


def load_screen_rules(path: Path = DEFAULT_RULES_PATH) -> ScreenRules:
    return ScreenRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class ScreenDecision:
    triage: Triage
    reasons: list[str]
    requires_escalation: bool
    rule_version: str
    signals: dict[str, float]


def score_screens(
    rules: ScreenRules, mood: list[int | None], loneliness: list[int | None]
) -> ScreenDecision:
    reasons: list[str] = []
    signals: dict[str, float] = {}
    for name, rule, answers, scale, count in (
        ("mood", rules.mood, mood, MOOD_SCALE, 2),
        ("loneliness", rules.loneliness, loneliness, LONELINESS_SCALE, 3),
    ):
        valid = [answer for answer in answers if type(answer) is int and answer in scale]
        if len(answers) != count or len(valid) != count:
            reasons.append(f"{name} screen incomplete")
            continue
        total = sum(valid)
        signals[name] = total
        if total >= rule.cutoff:
            reasons.append(f"{name} screen {total} >= {rule.cutoff} ({rule.id} {rule.version})")
    return ScreenDecision(
        triage=Triage.AMBER if reasons else Triage.GREEN,
        reasons=reasons,
        requires_escalation=False,
        rule_version=f"screens@{rules.version}",
        signals=signals,
    )
