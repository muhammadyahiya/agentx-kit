"""``MemoryManager`` — compacting cross-iteration memory.

The loop needs *some* recall of prior attempts (what the checker already
rejected, what the last approved artifact was) without dragging the entire
history into every prompt. The compacting strategy keeps a bounded rolling
summary: newest notes verbatim, older ones collapsed to a one-line digest.
"""
from __future__ import annotations


class MemoryManager:
    """Bounded rolling memory fed into maker/triage context.

    Args:
        max_chars: Soft cap on the rendered memory block. Older notes are
            dropped (oldest first) once the cap is exceeded.
        strategy: ``"compacting"`` (default, rolling window) or ``"none"``.
    """

    def __init__(self, max_chars: int = 2000, strategy: str = "compacting"):
        self.max_chars = max_chars
        self.strategy = strategy
        self._notes: list[str] = []

    def add(self, note: str) -> None:
        note = (note or "").strip()
        if note:
            self._notes.append(note)

    def add_verdict(self, subject: str | None, label: str, score: int, violations: list[str]) -> None:
        subj = f" [{subject}]" if subject else ""
        detail = f" — {'; '.join(violations)}" if violations else ""
        self.add(f"{label}{subj} score {score}/100{detail}")

    def render(self) -> str:
        """Return the memory block, compacted to fit ``max_chars``."""
        if self.strategy == "none" or not self._notes:
            return ""
        # Keep newest notes verbatim; drop oldest until we fit the cap.
        kept: list[str] = []
        total = 0
        for note in reversed(self._notes):
            line = f"- {note}"
            if total + len(line) + 1 > self.max_chars and kept:
                kept.append(f"- (+{len(self._notes) - len(kept)} earlier iterations elided)")
                break
            kept.append(line)
            total += len(line) + 1
        return "\n".join(reversed(kept))

    def __len__(self) -> int:
        return len(self._notes)
