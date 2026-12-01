# evergreen-agents

Agent-based support for elders. Built for the Qodo Hackathon (Nov 2 – Dec 2, 2026).

**Not a medical device. All data is synthetic.**

## What it does

evergreen-agents helps elders living on their own stay safe and connected. Two agents work today:

- **Health Sentinel** takes one vital reading (blood pressure or resting heart rate) and rates it green, amber
  or red. Fixed, versioned rules make that decision. An LLM only explains the result in plain language for the
  elder and the caregiver, and a fixed template is used if the model fails. A red reading is flagged for
  escalation. It runs from the command line or as a small HTTP API.
- **Wellbeing check-in** asks five short screening questions (a 2-question mood screen and a 3-item loneliness
  scale) that the elder answers in their own words. The model works out where each reply sits on the
  question's scale and quotes the words it relied on. Code checks that answer, offers numbered options when
  the model is unsure or down, and fixed rules report green or amber. It is a screen, not a diagnosis.

The rule behind both: **rules decide, the model only explains or interprets.** The project rules for people and
coding agents are in [`AGENTS.md`](AGENTS.md).

Planned next: daily check-ins with memory (Companion), an Orchestrator, a Safety guardrail on model text (#6),
and an Escalation service that alerts caregivers.

## Quick start (from a clean checkout)

You need **git**, **make**, **curl** (for the HTTP API examples) and **[uv](https://docs.astral.sh/uv/)**.
On a new Mac, the first `git` or `make` asks to install the Xcode Command Line Tools, which provide all three.
If `uv` is missing, install it with `brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`,
then open a new terminal. The project needs Python 3.12 or newer; uv installs it for you if it's missing.

```bash
git clone https://github.com/sksangita-labs/evergreen-agents.git
cd evergreen-agents
make install   # uv sync: creates .venv and installs the locked dependencies, expect "Installed N packages" (or "Checked N packages" when already installed)
make test      # pytest, offline, against a fake model: expect "... passed, 1 skipped"
make lint      # ruff + mypy (strict): expect "All checks passed!" and "Success: no issues found"
```

No API key, database or network access is needed for any of this. The one skipped test calls the real OpenAI
API and runs only when you opt in (see "Using a real model").

## Try it

Everything below runs offline with the default fake model. For Health Sentinel it returns a fixed
placeholder sentence ("This is a calm explanation from the fake model."), and it sends every check-in reply to
the numbered options. Caregiver times are always shown with the date, in UTC (AGENTS.md rule 6), so a reading
entered as `08:12+05:30` appears as `02:42 UTC`.

### Health Sentinel (command line)

```bash
uv run python -m agents.health_sentinel bp 186 104    # RED, escalate yes, caregiver message
uv run python -m agents.health_sentinel hr 128        # AMBER, escalate no
uv run python -m agents.health_sentinel hr 0          # invalid: prints the reason, exits 2, no triage
```

Options go **before** `bp` or `hr`:

- `--at 2026-11-06T08:12+05:30` sets when the reading was taken (default: now). It needs a timezone offset; a
  time without one is rejected.
- `--json` prints one JSON object (triage, escalation, reasons, rule version) for scripts.

```bash
uv run python -m agents.health_sentinel --json --at 2026-11-06T08:12+05:30 bp 186 104
```

### Wellbeing check-in

```bash
uv run python -m agents.wellbeing_checkin
```

It asks the five questions one at a time. Answer in your own words. With the fake model every reply goes to
the numbered options, so each question is answered twice: your words first, then an option number. It ends with
`Triage`, `Reasons`, `To elder` and, for amber, `To carer` lines, as in the piped run below. To try it without
typing, pipe the replies in:

```bash
printf 'most days\n2\nnearly every day\n3\noften\n3\nsometimes\n2\nhardly ever\n1\n' \
  | uv run python -m agents.wellbeing_checkin
```

Expect `Triage: AMBER` with two reasons and a caregiver line ending "A screen, not a diagnosis."

### HTTP API

```bash
PORT=8000 uv run python -m agents.health_sentinel.api
```

In a second terminal:

```bash
curl -s localhost:8000/health                                 # {"status": "ok"}
curl -s "localhost:8000/triage/bp?systolic=186&diastolic=104"  # the same result as the CLI, as JSON
curl -s -w ' %{http_code}\n' "localhost:8000/triage/hr?bpm=0"  # the problems, then 422: no triage
```

Stop the server with Ctrl-C (Python prints a `KeyboardInterrupt` traceback; that is normal).

Setting `API_TOKEN` makes `/triage` require `Authorization: Bearer <token>`. With a real model the server
refuses to start without it, so a public URL cannot spend your key. Logs show the path only, never the values.

**This local server speaks plain HTTP and listens on all interfaces (0.0.0.0).** Anyone on the same network can
reach it, and a token sent over plain HTTP can be read by anyone watching that network. Use it on your own
machine only. To share it, put it behind HTTPS, as the Railway deployment below does, and use a fresh token.

## Using a real model

The model only words the explanation (Health Sentinel) or interprets a reply (check-in). Rules decide the
result, and any model failure falls back to fixed text.

| Variable | Meaning |
|---|---|
| `LLM_PROVIDER` | `fake` (default, offline) or `openai` |
| `OPENAI_API_KEY` | required when `LLM_PROVIDER=openai` |
| `LLM_MODEL_SMALL` | model name, for example `gpt-5-mini` |
| `LLM_REASONING_EFFORT` | optional: `none`, `minimal`, `low`, `medium`, `high`, `xhigh` or `max`. Sent only when set. Lower effort answers faster. A model that does not accept the value gets a 400 and the template is shown. |

```bash
LLM_PROVIDER=openai OPENAI_API_KEY=... LLM_MODEL_SMALL=gpt-5-mini LLM_REASONING_EFFORT=minimal \
  uv run python -m agents.health_sentinel bp 186 104
```

Every model call has a 5-second limit. `gpt-5-mini` at its default reasoning effort often takes longer, so
every call falls back to the template; `LLM_REASONING_EFFORT=minimal` keeps it at about 1–2 seconds.

The `openai` provider is **demo-only until the Safety guardrail (#6) exists**: without it, model text reaches
the elder unchecked. Prompts contain reading values and, for the check-in, the elder's reply, so use synthetic
data only.

## Deploying the API

The demo API runs on Railway from `main` over HTTPS, using [`railway.json`](railway.json) (start command and
`/health` check). Set `LLM_PROVIDER`, `LLM_MODEL_SMALL`, `LLM_REASONING_EFFORT`, `OPENAI_API_KEY` and `API_TOKEN` as
service variables. A scheduled Checkly API check calls `/triage/bp?systolic=186&diastolic=104` with the token
and asserts `triage == red`, `requires_escalation == true` and the rule version.

## The software factory

How a ticket becomes a merged change, with every gate: [`docs/factory-diagram.md`](docs/factory-diagram.md).
In short:

1. **Ticket.** A GitHub issue with the problem, acceptance criteria, edge cases and the AGENTS.md rules that
   apply. Gate 1 checks its claims against the code with Qodo Codebase Wisdom before it is labelled.
2. **Build.** Adding the `ready-for-agent` label starts [`agent.yml`](.github/workflows/agent.yml): Codex
   implements the ticket with a read-only token, and a second job pushes `agent/ticket-<n>` and opens a PR.
3. **Review.** Qodo reviews the PR against AGENTS.md. Its review comment starts
   [`agent-fix.yml`](.github/workflows/agent-fix.yml): Codex fixes confirmed High and Medium findings, at most
   2 rounds (`fix-round-1`, `fix-round-2`). If it is stuck, it adds `agent-blocked`.
4. **Decide.** CI (`make lint`, `make test`) must pass. A person reviews changes to `core/rules/` and the
   threshold files (AGENTS.md rule 4), decides on any finding the agent disputes, and merges. Nothing merges
   automatically.

### Running the factory on your own copy

The workflows need these once per repository:

- **Secret** `OPENAI_API_KEY`: used by Codex in both agent workflows (Settings → Secrets and variables →
  Actions).
- **Labels** `ready-for-agent`, `agent-blocked`, `fix-round-1` and `fix-round-2`.
- **Qodo** installed on the repository (the Qodo GitHub app), so PRs get reviewed. Its settings are in
  [`.pr_agent.toml`](.pr_agent.toml). On earlier runs Qodo did not always review PRs opened by the automation
  on its own. If an agent PR has no Qodo review comment after a few minutes, comment `/agentic_review` on it:
  the fix round only starts from Qodo's review comment.
- **Settings → Actions → General → Workflow permissions:** tick "Allow GitHub Actions to create and approve
  pull requests". In an organisation, turn it on at the organisation level first. Without it the PR step fails
  with "GitHub Actions is not permitted to create or approve pull requests".
- **Who can start it:** only someone with admin or maintain permission on the repository can start the agent
  by adding the label, or re-run it.

Things to know:

- **CI does not start by itself on agent PRs.** GitHub does not run workflows for a PR opened or pushed with the
  workflow's own token. Close and reopen the PR (or push a commit yourself) to run CI.
- **Re-running the PR step:** if `agent/ticket-<n>` already exists from an earlier attempt, the job stops and
  says so. Check the branch, delete it if it is a leftover, and re-run the job; it rebuilds the branch from the
  same saved patch.
- **Local review before a PR:** `qodo review` (see "Running Qodo locally" in AGENTS.md).

## Adding a vital

AGENTS.md rule 5 says a new vital arrives with its rules, units and tests. Use the Claude Code skill
`check-new-vital` ([`SKILL.md`](.claude/skills/check-new-vital/SKILL.md)) to audit a vital. Its first step runs
a script that lists the missing pieces:

```bash
uv run python .claude/skills/check-new-vital/scripts/check_vital.py heart_rate hr main
```

The script's `PASS` is not the result on its own. The skill also compares thresholds with their source and
checks the elder and caregiver wording and the bad-input tests by hand, and reports PASS only if those find no
problem. Changes to `core/rules/` and `thresholds.yaml` still need human review (rule 4).

## Layout

- `core/contracts.py`: shared schemas (`VitalReading`, `AgentResult`, `Triage`)
- `core/rules/`: `thresholds.yaml` and `screens.yaml`, and the code that applies them
- `core/llm/`: the only LLM client, with prompts, timeout and fallback
- `agents/health_sentinel/`: CLI and HTTP API for one reading
- `agents/wellbeing_checkin/`: the check-in
- `evals/`, `tests/`: triage cases and tests
- `docs/`: the factory diagram, the hackathon log and evidence
