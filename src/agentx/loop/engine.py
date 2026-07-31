"""``LoopEngine`` — the loop itself.

Every line separating this from ``while True`` is marked ``# LOOP:``. The
execution model is::

    evidence → triage → attempt( maker → checker → gate ) → state → repeat

and it is bounded three ways: ``max_attempts`` (retries), ``max_tokens_per_run``
(hard budget) with a soft brake at ``pause_at_budget_pct``, and a guaranteed
``on_escalate`` when it exhausts without an APPROVE. Agents are pluggable via a
decorator API; if none are registered the engine builds the default
triage/maker/checker agents from the config.
"""
from __future__ import annotations

from typing import Callable

from rich.console import Console

from .agents import CheckerAgent, MakerAgent, TriageAgent
from .config import LoopConfig
from .memory import MemoryManager
from .state import StateManager
from .verify import Verdict

console = Console()


class LoopEngine:
    """Runs a bounded, verified, stateful work loop for a ``LoopConfig``."""

    def __init__(self, config: LoopConfig, prompts_dir: str | None = None, state_root=None):
        self.config = config
        self.prompts_dir = prompts_dir
        self.state = StateManager(config.name, root=state_root)
        self.memory = MemoryManager(strategy=config.memory_strategy)

        # Registered callbacks (decorator API). None → use default agents.
        self._maker: Callable | None = None
        self._checker: Callable | None = None
        self._evidence: Callable | None = None
        self._triage: Callable | None = None
        self._on_escalate: Callable | None = None
        self._on_approve: Callable | None = None

        # Lazily-built default agents.
        self._maker_agent: MakerAgent | None = None
        self._checker_agent: CheckerAgent | None = None
        self._triage_agent: TriageAgent | None = None

        self._last_violations: list[str] = []
        self.last_output: str = ""

    @classmethod
    def from_config(cls, path: str = "LOOP.md", **kwargs) -> "LoopEngine":
        """Build an engine from a ``LOOP.md`` contract file."""
        return cls(LoopConfig.from_loop_md(path), **kwargs)

    # ── decorator API ────────────────────────────────────────────────────────
    def maker(self, fn: Callable) -> Callable:
        """Register the agent that produces one increment: ``fn(evidence, plan, state) -> str``."""
        self._maker = fn
        return fn

    def checker(self, fn: Callable) -> Callable:
        """Register the adversarial verifier: ``fn(output, evidence) -> Verdict``."""
        self._checker = fn
        return fn

    def evidence(self, fn: Callable) -> Callable:
        """Register the evidence gatherer (tools only, no LLM): ``fn(subject) -> dict``."""
        self._evidence = fn
        return fn

    def triage(self, fn: Callable) -> Callable:
        """Register the triage planner: ``fn(evidence, state) -> str``."""
        self._triage = fn
        return fn

    def on_escalate(self, fn: Callable) -> Callable:
        """Register the escalation handler: ``fn(state, history)`` (fires on non-approval)."""
        self._on_escalate = fn
        return fn

    def on_approve(self, fn: Callable) -> Callable:
        """Register the success handler: ``fn(output, verdict, state)``."""
        self._on_approve = fn
        return fn

    # ── default-agent accessors ──────────────────────────────────────────────
    def _get_maker(self) -> MakerAgent:
        if self._maker_agent is None:
            self._maker_agent = MakerAgent(self.config, self.prompts_dir)
        return self._maker_agent

    def _get_checker(self) -> CheckerAgent:
        if self._checker_agent is None:
            self._checker_agent = CheckerAgent(self.config, self.prompts_dir)
        return self._checker_agent

    def _get_triage(self) -> TriageAgent:
        if self._triage_agent is None:
            self._triage_agent = TriageAgent(self.config, self.prompts_dir)
        return self._triage_agent

    # ── execution ────────────────────────────────────────────────────────────
    def run_once(self, subject: str | None = None) -> Verdict:
        """Execute one full iteration and return the final ``Verdict``."""
        from ..reliability import UsageTracker

        cfg = self.config
        tracker = UsageTracker()
        callbacks = [tracker.as_callback()]
        has_custom_checker = self._checker is not None

        # LOOP: gather evidence first — a number not here is a hallucination.
        evidence: dict = {}
        if self._evidence:
            console.print(f"▸ fetching evidence{f' for {subject}' if subject else ''}", style="dim")
            evidence = self._evidence(subject) or {}

        # LOOP: triage — read evidence, plan the work. A custom triage always
        # runs; the default (LLM) triage runs only in default-agent mode, so a
        # hand-wired custom maker isn't forced into an unwanted model call.
        _, triage_model = cfg.resolved_triage
        if self._triage:
            console.print(f"▸ triage ({triage_model})", style="dim")
            plan = self._triage(evidence, self.state.load()) or ""
        elif self._maker is None:
            console.print(f"▸ triage ({triage_model})", style="dim")
            plan, _ = self._get_triage().plan(evidence, self.state.load(), callbacks)
        else:
            plan = ""

        memory_block = self.memory.render()
        _, maker_model = cfg.resolved_maker
        _, checker_model = cfg.resolved_checker
        budget_ceiling = cfg.max_tokens_per_run * cfg.pause_at_budget_pct / 100

        approved = False
        last_verdict: Verdict | None = None
        self._last_violations = []

        # LOOP: bounded retry — the core of the loop.
        for attempt in range(1, cfg.max_attempts + 1):
            # LOOP: soft budget brake.
            if tracker.total_tokens >= budget_ceiling:
                console.print(
                    f"⚠ budget brake at {cfg.pause_at_budget_pct}% "
                    f"({tracker.total_tokens:,}/{cfg.max_tokens_per_run:,} tokens)",
                    style="yellow",
                )
                break

            t0 = tracker.total_tokens

            # LOOP: maker produces one increment.
            console.print(f"▸ attempt {attempt}/{cfg.max_attempts}: implementer ({maker_model})", style="dim")
            output = self._run_maker(evidence, plan, memory_block, callbacks)

            # LOOP: adversarial checker — fresh context, different model, independent.
            console.print(f"▸ attempt {attempt}/{cfg.max_attempts}: verifier ({checker_model})", style="dim")
            verdict = self._run_checker(output, evidence, attempt, callbacks)

            # Fold custom-checker self-reported tokens into the budget (no callback there).
            if has_custom_checker and verdict.tokens_used:
                tracker.record(verdict.tokens_used)
            verdict.tokens_used = tracker.total_tokens - t0

            console.print(str(verdict), style="green" if verdict.passed else "red")
            self.memory.add_verdict(subject, verdict.label, verdict.score, verdict.violations)
            last_verdict = verdict

            # LOOP: gate — approve, or loop back with the violations as feedback.
            if verdict.passed:
                approved = True
                self.last_output = output
                if self._on_approve:
                    ctx = {**self.state.load(), "current_subject": subject}
                    self._on_approve(output, verdict, ctx)
                break
            self._last_violations = verdict.violations

        # LOOP: exhausted (or budget-halted) without approval — escalate, never fail silently.
        if not approved:
            final = last_verdict or Verdict(passed=False, score=0, attempt=0)
            console.print(f"✗ no approval in {cfg.max_attempts} attempts — escalating", style="red bold")
            if self._on_escalate:
                self._on_escalate(self.state.load(), self.state.history())
        else:
            final = last_verdict  # type: ignore[assignment]

        # LOOP: always write state, even on failure.
        self.state.update(subject=subject, verdict=final, tokens=tracker.total_tokens)
        return final

    def run(self, subjects: list[str] | None = None) -> list[Verdict]:
        """Run over a list of subjects (or once, if none given)."""
        if not subjects:
            return [self.run_once()]
        return [self.run_once(s) for s in subjects]

    def _run_maker(self, evidence, plan, memory_block, callbacks) -> str:
        if self._maker:
            return self._maker(evidence, plan, self.state.load()) or ""
        output, _ = self._get_maker().make(
            evidence, plan, memory=memory_block, violations=self._last_violations, callbacks=callbacks
        )
        return output

    def _run_checker(self, output, evidence, attempt, callbacks) -> Verdict:
        if self._checker:
            verdict = self._checker(output, evidence)
            verdict.attempt = attempt
            # The gate is authoritative: re-derive `passed` from the threshold.
            verdict.passed = verdict.score >= self.config.min_verifier_score
            return verdict
        return self._get_checker().check(output, evidence, attempt=attempt, callbacks=callbacks)

    # ── introspection ────────────────────────────────────────────────────────
    def audit(self) -> dict:
        """Score this loop against the 7 Loop Readiness Principles."""
        from .audit import score_loop

        return score_loop(self)

    def cost(self, dry_run: bool = False) -> dict:
        """Estimate token cost for one full run."""
        from .audit import estimate_cost

        return estimate_cost(self.config, dry_run=dry_run)
