"""The three loop agents: triage, maker (implementer), checker (adversarial verifier).

Each builds its chat model through ``agentx.providers.get_chat_model`` (or
``agentx.structured.structured_model`` for the checker's typed output), resolving
its ``(provider, model)`` from the ``LoopConfig``. Prompts load from a project's
``prompts/`` directory when present, else from the packaged defaults next to this
module. Every call runs with a fresh context — no shared history — which is what
makes the checker an independent second opinion rather than an echo of the maker.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from .config import LoopConfig
from .verify import Verdict

_PROMPTS_DIR = Path(__file__).parent / "prompts"


def load_prompt(name: str, prompts_dir: Path | str | None = None) -> str:
    """Load ``{name}.md`` from ``prompts_dir`` if it exists, else the packaged default."""
    if prompts_dir:
        candidate = Path(prompts_dir) / f"{name}.md"
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    return (_PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def _tokens_from(response) -> int:
    """Best-effort token count from a LangChain response message."""
    meta = getattr(response, "usage_metadata", None) or {}
    if isinstance(meta, dict) and meta.get("total_tokens"):
        return int(meta["total_tokens"])
    rmeta = getattr(response, "response_metadata", None) or {}
    usage = rmeta.get("token_usage") or rmeta.get("usage") or {}
    return int(usage.get("total_tokens", 0) or 0)


class CheckerResult(BaseModel):
    """Structured judgement the checker model is asked to return."""

    score: int = Field(..., ge=0, le=100, description="Quality score 0-100.")
    passed: bool = Field(..., description="Whether the output is trustworthy enough to publish.")
    violations: list[str] = Field(
        default_factory=list,
        description="Concrete, specific problems: fabrications, unsupported claims, overconfidence.",
    )


class TriageAgent:
    """Reads evidence + prior state, returns a short plan for the maker."""

    def __init__(self, config: LoopConfig, prompts_dir: Path | str | None = None):
        self.config = config
        self.system = load_prompt("triage", prompts_dir)
        self._llm = None

    def _model(self):
        if self._llm is None:
            from ..providers import get_chat_model

            provider, model = self.config.resolved_triage
            self._llm = get_chat_model(provider, model, temperature=self.config.temperature)
        return self._llm

    def plan(self, evidence: dict, state: dict, callbacks: list | None = None) -> tuple[str, int]:
        from langchain_core.messages import HumanMessage, SystemMessage

        human = f"EVIDENCE:\n{evidence}\n\nPRIOR STATE:\n{state.get('last_run', {})}"
        resp = self._model().invoke(
            [SystemMessage(self.system), HumanMessage(human)],
            config={"callbacks": callbacks} if callbacks else None,
        )
        return str(resp.content or ""), _tokens_from(resp)


class MakerAgent:
    """Produces one increment of grounded work per attempt."""

    def __init__(self, config: LoopConfig, prompts_dir: Path | str | None = None):
        self.config = config
        self.system = load_prompt("maker", prompts_dir)
        self._llm = None

    def _model(self):
        if self._llm is None:
            from ..providers import get_chat_model

            provider, model = self.config.resolved_maker
            self._llm = get_chat_model(provider, model, temperature=self.config.temperature)
        return self._llm

    def make(
        self,
        evidence: dict,
        plan: str,
        memory: str = "",
        violations: list[str] | None = None,
        callbacks: list | None = None,
    ) -> tuple[str, int]:
        from langchain_core.messages import HumanMessage, SystemMessage

        parts = [f"EVIDENCE:\n{evidence}", f"TRIAGE PLAN:\n{plan}"]
        if memory:
            parts.append(f"MEMORY (prior iterations):\n{memory}")
        if violations:
            parts.append("VIOLATIONS to fix from your last attempt:\n" + "\n".join(f"- {v}" for v in violations))
        resp = self._model().invoke(
            [SystemMessage(self.system), HumanMessage("\n\n".join(parts))],
            config={"callbacks": callbacks} if callbacks else None,
        )
        return str(resp.content or ""), _tokens_from(resp)


class CheckerAgent:
    """Adversarially grades a maker output against the evidence; returns a Verdict."""

    def __init__(self, config: LoopConfig, prompts_dir: Path | str | None = None):
        self.config = config
        self.system = load_prompt("checker", prompts_dir)
        self._llm = None

    def _model(self):
        if self._llm is None:
            from ..structured import structured_model

            provider, model = self.config.resolved_checker
            self._llm = structured_model(CheckerResult, provider, model, temperature=0)
        return self._llm

    def check(self, output: str, evidence: dict, attempt: int = 1, callbacks: list | None = None) -> Verdict:
        from langchain_core.messages import HumanMessage, SystemMessage

        human = f"EVIDENCE:\n{evidence}\n\nIMPLEMENTER OUTPUT:\n{output}"
        result: CheckerResult = self._model().invoke(
            [SystemMessage(self.system), HumanMessage(human)],
            config={"callbacks": callbacks} if callbacks else None,
        )
        # The gate is authoritative on pass/fail; trust the score against threshold
        # rather than the model's self-reported `passed` flag.
        passed = result.score >= self.config.min_verifier_score
        return Verdict(passed=passed, score=result.score, violations=list(result.violations), attempt=attempt)
