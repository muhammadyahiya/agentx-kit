"""Shared helpers for loop patterns: evidence HTTP fetch + artifact publishing.

Evidence gatherers follow the rest of ``agentx.tools``: stdlib ``urllib`` only,
credentials from env vars, and a diagnostic ``{"ok": False, "error": ...}`` dict
instead of an exception when misconfigured or on a network error — so a missing
API key degrades gracefully instead of crashing the loop.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

_TIMEOUT = 15


def http_get_json(url: str, headers: dict | None = None, timeout: int = _TIMEOUT) -> dict:
    """GET ``url`` and parse JSON; return a diagnostic dict on any failure."""
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return {"ok": True, "data": json.loads(raw) if raw else {}}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return {"ok": False, "error": f"HTTP {exc.code} {exc.reason}: {detail[:300]}"}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": f"URL error: {exc.reason}"}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid JSON response: {exc}"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("evidence fetch failed for %s: %s", url, exc)
        return {"ok": False, "error": str(exc)}


def publish_artifact(subject: str | None, content: str, artifacts_dir: str | Path = "artifacts", suffix: str = "md") -> str:
    """Write ``content`` to ``artifacts/{subject}_{date}.{suffix}`` and return the path."""
    out_dir = Path(artifacts_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = (subject or "output").replace("/", "-")
    out_path = out_dir / f"{stem}_{date.today().isoformat()}.{suffix}"
    out_path.write_text(content, encoding="utf-8")
    return str(out_path)
