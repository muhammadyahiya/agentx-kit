"""Daily-triage pattern: label/prioritise open GitHub issues on a schedule.

Evidence is the list of open issues for a repo (GitHub REST API, read with a
``GITHUB_TOKEN`` — public repos work unauthenticated but are rate-limited). The
maker proposes labels/assignees; the checker verifies each proposal against the
actual issue data before anything is posted.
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


def fetch_evidence(repo: str | None) -> dict:
    """Gather open issues for ``owner/repo`` (excludes pull requests)."""
    if not repo or "/" not in repo:
        return {"ok": False, "error": "repo must be 'owner/name'"}
    res = http_get_json(f"https://api.github.com/repos/{repo}/issues?state=open&per_page=30", _headers())
    if not res["ok"]:
        return {"ok": False, "error": res["error"], "repo": repo}
    issues = [
        {"number": i["number"], "title": i.get("title"), "labels": [label_name(x) for x in i.get("labels", [])],
         "assignee": (i.get("assignee") or {}).get("login")}
        for i in res["data"] if "pull_request" not in i
    ]
    return {"ok": True, "repo": repo, "open_issue_count": len(issues), "issues": issues}


def label_name(label) -> str:
    return label.get("name") if isinstance(label, dict) else str(label)


def build_engine(repo: str = "", config: LoopConfig | None = None, **cfg_kwargs) -> LoopEngine:
    """Return a ``LoopEngine`` wired to triage open issues for ``repo``."""
    if config is None:
        config = LoopConfig(
            name="daily-triage",
            purpose=f"Triage open issues for {repo or '<repo>'}: propose labels and assignees.",
            trigger_type=TriggerType.CRON,
            schedule="0 9 * * 1-5",
            autonomy_tier=AutonomyTier.L2,
            done_criteria=["every open issue is assessed", "proposed labels match the issue content"],
            **cfg_kwargs,
        )
    engine = LoopEngine(config)
    engine.evidence(fetch_evidence)
    return engine
