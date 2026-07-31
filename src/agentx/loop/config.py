"""``LoopConfig`` — every human-decided knob of a loop, in one validated place.

The single most important rule lives here: the **checker model must differ from
the maker model**. Same model = same training = same blind spots = fabrications
approved. It is enforced by a Pydantic validator so it cannot be bypassed.

Model strings are stored bare (e.g. ``"claude-haiku-4-5"``) and their provider
is inferred (``infer_provider``) unless given explicitly, so a ``LOOP.md`` can
name just a model and still route through ``agentx.providers.get_chat_model``.
"""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator


class AutonomyTier(str, Enum):
    """How much the loop is trusted to act on its own."""

    L1 = "L1"   # report only — a human decides all actions
    L2 = "L2"   # proposes changes — a human reviews before apply
    L3 = "L3"   # unattended — proven guardrails required; never start here


class TriggerType(str, Enum):
    """What kicks off an iteration."""

    CRON = "cron"
    WEBHOOK = "webhook"
    WATCH = "watch"
    MANUAL = "manual"
    EVENT = "event"


# Ordered prefix → provider rules. First match wins. Providers are agentx
# provider ids (see agentx.providers.catalog.MODELS): note "gemini", not "google".
_PROVIDER_PREFIXES: tuple[tuple[str, str], ...] = (
    ("claude", "anthropic"),
    ("gpt", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("chatgpt", "openai"),
    ("gemini", "gemini"),
    ("command", "cohere"),
    ("llama", "ollama"),
    ("qwen", "ollama"),
    ("mistral", "ollama"),
    ("gemma", "ollama"),
    ("phi", "ollama"),
    ("codellama", "ollama"),
    ("deepseek", "ollama"),
)


def infer_provider(model: str) -> str:
    """Infer an agentx provider id from a bare model string.

    Handles ``provider/model`` forms (OpenRouter style) by taking the prefix,
    then falls back to a substring/prefix match against known model families.
    Defaults to ``"openai"`` when nothing matches — callers can always set an
    explicit ``*_provider`` to override.
    """
    m = (model or "").strip().lower()
    if not m:
        return "openai"
    # "anthropic/claude-...", "openai/gpt-..." → trust the explicit prefix.
    if "/" in m:
        head = m.split("/", 1)[0]
        if head in {"openai", "anthropic", "google", "gemini", "meta-llama", "mistralai", "qwen", "deepseek", "cohere"}:
            return "gemini" if head == "google" else ("ollama" if head in {"meta-llama", "mistralai", "qwen", "deepseek"} else head)
    for prefix, provider in _PROVIDER_PREFIXES:
        if m.startswith(prefix) or f"-{prefix}" in m or f".{prefix}" in m:
            return provider
    return "openai"


class LoopConfig(BaseModel):
    """Validated configuration for one loop (mirrors the ``LOOP.md`` front-matter)."""

    name: str
    purpose: str = ""
    trigger_type: TriggerType = TriggerType.MANUAL
    schedule: str | None = None             # cron expression when trigger=cron

    # ── bounds / gates ──────────────────────────────────────────────────────
    max_attempts: int = Field(3, ge=1, le=20)          # bounded retries per iteration
    max_tokens_per_run: int = Field(120_000, ge=1000)  # hard budget cap
    pause_at_budget_pct: int = Field(80, ge=50, le=99)  # soft brake
    min_verifier_score: int = Field(80, ge=0, le=100)   # gate threshold

    # ── models (checker MUST differ from maker) ─────────────────────────────
    maker_model: str = "claude-sonnet-4-6"
    checker_model: str = "claude-haiku-4-5"
    triage_model: str | None = None            # defaults to checker_model
    # Optional explicit providers; blank → inferred from the model string.
    maker_provider: str | None = None
    checker_provider: str | None = None
    triage_provider: str | None = None
    temperature: float = 0.2

    # ── behaviour ───────────────────────────────────────────────────────────
    autonomy_tier: AutonomyTier = AutonomyTier.L2
    done_criteria: list[str] = Field(default_factory=list)
    guardrails: list[str] = Field(default_factory=list)
    denylist: list[str] = Field(default_factory=list)
    memory_strategy: str = "compacting"
    escalate_after: int = Field(3, ge=1)

    # ── resolved-provider helpers ───────────────────────────────────────────
    @property
    def resolved_maker(self) -> tuple[str, str]:
        return (self.maker_provider or infer_provider(self.maker_model), self.maker_model)

    @property
    def resolved_checker(self) -> tuple[str, str]:
        return (self.checker_provider or infer_provider(self.checker_model), self.checker_model)

    @property
    def resolved_triage(self) -> tuple[str, str]:
        model = self.triage_model or self.checker_model
        provider = self.triage_provider or (self.checker_provider if not self.triage_model else None) or infer_provider(model)
        return (provider, model)

    @model_validator(mode="after")
    def checker_differs_from_maker(self) -> "LoopConfig":
        if self.resolved_checker == self.resolved_maker:
            raise ValueError(
                "checker_model must differ from maker_model. "
                "Same model = same blind spots = hallucinations slip through. "
                f"Got: {self.maker_model!r} for both."
            )
        return self

    @classmethod
    def from_loop_md(cls, path: str = "LOOP.md") -> "LoopConfig":
        """Load a ``LoopConfig`` from a ``LOOP.md`` file's YAML front-matter.

        The front-matter is the block between the first pair of ``---`` fences.
        The ``trigger`` block (``type``/``schedule``) is flattened into
        ``trigger_type``/``schedule``.
        """
        from pathlib import Path

        try:
            import yaml
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "Reading LOOP.md needs PyYAML. Install it with:\n"
                "    pip install 'agentx-kit[loop]'   # or: pip install pyyaml"
            ) from exc

        text = Path(path).read_text(encoding="utf-8")
        front = _extract_front_matter(text)
        data = yaml.safe_load(front) or {}
        return cls(**_normalise_loop_md(data))


def _extract_front_matter(text: str) -> str:
    """Return the YAML block between the first two ``---`` fences (or '' if none)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    out: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        out.append(line)
    return "\n".join(out)


def _normalise_loop_md(data: dict) -> dict:
    """Flatten a LOOP.md dict (nested ``trigger``) into LoopConfig kwargs."""
    data = dict(data)
    trigger = data.pop("trigger", None)
    if isinstance(trigger, dict):
        if "type" in trigger:
            data.setdefault("trigger_type", trigger["type"])
        if "schedule" in trigger:
            data.setdefault("schedule", trigger["schedule"])
    # Coerce list-of-strings fields defensively: a YAML line like
    # "- Fix bug: details" parses as a dict, not a string.
    for key in ("done_criteria", "guardrails", "denylist"):
        if isinstance(data.get(key), list):
            data[key] = [_stringify(item) for item in data[key]]

    # Drop keys LoopConfig doesn't model (e.g. free-text prose fields).
    allowed = set(LoopConfig.model_fields)
    return {k: v for k, v in data.items() if k in allowed}


def _stringify(item) -> str:
    """Render a YAML list item as a string (dicts → 'key — value')."""
    if isinstance(item, dict):
        return "; ".join(f"{k} — {v}" for k, v in item.items())
    return str(item)
