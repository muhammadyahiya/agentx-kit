# Loop Engineering (`agentx loop`)

**Loop Engineering** is about designing systems that *prompt agents* — not writing
one-shot prompts and hoping. A loop runs a bounded, verified, stateful cycle:

```
evidence → triage → maker → adversarial checker → gate → state → repeat
```

Instead of a model answering from memory (and hallucinating numbers), the loop
gathers **evidence** with tools first, has a **maker** produce an increment
grounded in that evidence, and has an **independent checker** — a *different
model* — adversarially grade it. Only work that clears the gate is published; the
rest loops back with the checker's violations as feedback until it passes, the
budget runs out, or the attempts are exhausted (which **always** escalates).

```bash
pip install "agentx-kit[loop]"
```

## The five non-negotiables

| Rule | Why | Enforced by |
|---|---|---|
| **Checker ≠ maker model** | Same model = same blind spots = fabrications approved | `LoopConfig` validator (raises on identical) |
| **Evidence before any LLM call** | A number not in the evidence table is a hallucination | `@engine.evidence` runs first |
| **State survives the process** | Restart-safe, audit-able | `STATE.md` + `STATE.json` + `run-log.jsonl` |
| **Budget is a hard cap** | Loops can't run away | `max_tokens_per_run` + soft brake at `pause_at_budget_pct` |
| **Escalation always fires** | Never fail silently | `on_escalate` on exhaustion |

## Quick start

```bash
agentx loop new --yes --pattern equity-research --name my-loop
cd my-loop
cp .env.example .env        # add provider + tool credentials
uv venv && uv sync

agentx loop run --evidence  # raw tool output, no LLM (debug your tools)
agentx loop run --naive     # BASELINE: one prompt, no evidence, no checker — it hallucinates
agentx loop run             # the real loop
agentx loop status          # STATE.md: last verdict, budget, history
agentx loop audit --suggest # 7-principle readiness score
agentx loop deploy --target github-actions
```

Run `--naive` and the real loop back to back — the contrast (fabricated figures
vs. grounded, verified output) is the entire point.

## The library API

```python
from agentx.loop import LoopEngine, LoopConfig, Verdict

engine = LoopEngine(LoopConfig(
    name="equity-research",
    maker_model="claude-sonnet-4-6",   # implementer
    checker_model="claude-haiku-4-5",  # independent verifier (MUST differ)
    max_attempts=3,
    max_tokens_per_run=120_000,
    min_verifier_score=80,
))

@engine.evidence
def gather(subject):
    return {"price": 189.5, "high_52wk": 199.6}   # tools only — no LLM

@engine.on_approve
def publish(output, verdict, state):
    ...   # write the artifact

engine.run(["AAPL", "MSFT"])
```

If you don't register a maker/checker, the engine builds default agents from the
config and the prompts in `prompts/` (`triage.md`, `maker.md`, `checker.md`).

## Built-in patterns

`equity-research` (flagship, Finnhub evidence), `daily-triage`, `pr-babysitter`,
`ci-sweeper` (GitHub evidence), and `goal-driven` (stops when every
`done_criteria` passes). Each degrades gracefully without its API key. Pick one
with `agentx loop new --pattern <name>` or `agentx loop run --pattern <name>`.

## Autonomy tiers

| Tier | Behaviour | Use when |
|---|---|---|
| **L1** | Report only — a human decides all actions | First runs; unknown reliability |
| **L2** | Proposes changes / drafts — human reviews before apply | ≥2 weeks of consistent APPROVE |
| **L3** | Unattended — applies changes autonomously | Proven guardrails + denylist + escalation. Never start here |

`agentx loop audit` scores L3-without-guardrails as zero — the audit won't call a
loop ready to run unattended until it actually is.
