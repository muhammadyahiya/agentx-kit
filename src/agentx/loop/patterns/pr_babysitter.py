"""PR-babysitter pattern: review a GitHub pull request grounded in its real diff.

Evidence is the PR metadata + changed files + CI status. The maker writes a
review comment that must cite actual changed lines; the checker rejects any
comment that references code not in the diff.
"""
from __future__ import annotations

import os

from ..config import AutonomyTier, LoopConfig, TriggerType
from ..engine import LoopEngine
from ._common import http_get_json


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "agentx-loop/1.0"}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def fetch_evidence(subject: str | None) -> dict:
    """Gather PR metadata + changed files for ``owner/repo#number`` (or ``owner/repo/number``)."""
    if not subject:
        return {"ok": False, "error": "subject must be 'owner/repo#number'"}
    key = subject.replace("#", "/")
    parts = key.split("/")
    if len(parts) != 3:
        return {"ok": False, "error": "subject must be 'owner/repo#number'"}
    owner, repo, number = parts
    base = f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}"
    pr = http_get_json(base, _headers())
    if not pr["ok"]:
        return {"ok": False, "error": pr["error"], "pr": subject}
    files = http_get_json(f"{base}/files?per_page=50", _headers())
    d = pr["data"]
    return {
        "ok": True,
        "pr": subject,
        "title": d.get("title"),
        "state": d.get("state"),
        "additions": d.get("additions"),
        "deletions": d.get("deletions"),
        "changed_files": [
            {"filename": f.get("filename"), "status": f.get("status"),
             "additions": f.get("additions"), "deletions": f.get("deletions")}
            for f in (files["data"] if files["ok"] else [])
        ],
    }


def build_engine(config: LoopConfig | None = None, **cfg_kwargs) -> LoopEngine:
    """Return a ``LoopEngine`` wired to review a pull request."""
    if config is None:
        config = LoopConfig(
            name="pr-babysitter",
            purpose="Write a PR review that cites only lines present in the diff.",
            trigger_type=TriggerType.WEBHOOK,
            autonomy_tier=AutonomyTier.L2,
            done_criteria=["every cited line exists in the diff", "no invented file paths"],
            **cfg_kwargs,
        )
    engine = LoopEngine(config)
    engine.evidence(fetch_evidence)
    return engine
