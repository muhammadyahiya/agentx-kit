"""The ``Verdict`` — the adversarial checker's structured judgement of one attempt.

A verdict is what the gate reads: a score 0–100, a pass/fail flag, and the list
of concrete violations the checker found. The maker's next attempt is fed those
violations verbatim, which is how the loop converges.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Verdict:
    """The checker's judgement of a single maker attempt.

    Attributes:
        passed: True when the output cleared the gate (``score >= min_verifier_score``).
        score: Quality score in 0–100 assigned by the adversarial checker.
        violations: Concrete, specific problems found (fabrications, unsupported
            claims, overconfidence, …). Fed back into the next maker attempt.
        attempt: 1-based index of the attempt this verdict grades.
        tokens_used: Tokens consumed producing + checking this attempt.
    """

    passed: bool
    score: int
    violations: list[str] = field(default_factory=list)
    attempt: int = 1
    tokens_used: int = 0

    @property
    def label(self) -> str:
        return "APPROVE" if self.passed else "REJECT"

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "score": self.score,
            "violations": list(self.violations),
            "attempt": self.attempt,
            "tokens_used": self.tokens_used,
        }

    def __str__(self) -> str:
        lines = [f"⚖ {self.label} · score {self.score}/100"]
        if self.violations:
            lines += [f"  · {v}" for v in self.violations]
        return "\n".join(lines)
