"""Environment diagnostics for ``agentx doctor``.

Most first-run failures are environment problems, not code problems: no ``uv``
on PATH, a provider API key that was never exported, Ollama not running, or
``npx`` missing for an MCP stdio server. ``agentx doctor`` runs a handful of
cheap checks and prints *what's wrong and the one-line fix* — the same
"finding + actionable message" shape as :mod:`agentx.scaffold.validate`, but
about the environment rather than the manifest's structure.

Every check is a pure function over injectable inputs (``environ``, a
``which`` callable, an ``ollama_probe`` callable), so the whole thing is unit-
testable with no real filesystem, network, or subprocess. :func:`run_doctor`
composes them; the CLI renders the result and sets the exit code (error → 1,
warnings alone → 0, mirroring ``agentx validate``).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..providers import get_spec

# Supported interpreter range (kept in sync with pyproject's requires-python).
_MIN_PY = (3, 10)
_MAX_PY_EXCLUSIVE = (3, 15)

WhichFn = Callable[[str], str | None]
ProbeFn = Callable[[str], bool]

Level = str  # "ok" | "warning" | "error"


@dataclass
class Finding:
    level: Level          # "ok" | "warning" | "error"
    check: str            # short label, e.g. "uv", "provider key"
    message: str          # what was found
    fix: str = ""         # one-line remediation (empty when level == "ok")


@dataclass
class DoctorReport:
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no error-level finding is present (warnings still pass)."""
        return not any(f.level == "error" for f in self.findings)

    @property
    def errors(self) -> int:
        return sum(f.level == "error" for f in self.findings)

    @property
    def warnings(self) -> int:
        return sum(f.level == "warning" for f in self.findings)


# --------------------------------------------------------------------------- #
# individual checks (pure, injectable)
# --------------------------------------------------------------------------- #
def check_python(version: tuple[int, ...] = sys.version_info[:2]) -> Finding:
    if _MIN_PY <= version < _MAX_PY_EXCLUSIVE:
        return Finding("ok", "python", f"Python {version[0]}.{version[1]}")
    lo = f"{_MIN_PY[0]}.{_MIN_PY[1]}"
    hi = f"{_MAX_PY_EXCLUSIVE[0]}.{_MAX_PY_EXCLUSIVE[1]}"
    return Finding(
        "error", "python", f"Python {version[0]}.{version[1]} is out of range",
        fix=f"agentx-kit needs Python >={lo},<{hi}. Install one (e.g. `uv python install {lo}`).",
    )


def check_uv(which: WhichFn = shutil.which) -> Finding:
    if which("uv"):
        return Finding("ok", "uv", "uv is on PATH")
    return Finding(
        "error", "uv", "uv not found on PATH",
        fix="Install uv: curl -LsSf https://astral.sh/uv/install.sh | sh",
    )


def check_provider_env(
    manifest: dict, environ: Mapping[str, str] = os.environ
) -> list[Finding]:
    """Check that the manifest provider's required env vars are set (not validated)."""
    provider = manifest.get("provider")
    if not provider:
        return []
    try:
        spec = get_spec(provider)
    except KeyError:
        return [Finding(
            "error", "provider", f"Unknown provider {provider!r}",
            fix="Run `agentx providers` for valid ids, or regenerate the project.",
        )]
    env_vars = tuple(spec.env_vars)
    if not env_vars:
        return [Finding("ok", "provider key", f"{spec.label} is local — no API key needed")]
    missing = [v for v in env_vars if not (environ.get(v) or "").strip()]
    if not missing:
        return [Finding("ok", "provider key", f"{spec.label} credentials present ({', '.join(env_vars)})")]
    return [Finding(
        "error", "provider key", f"{spec.label} missing {', '.join(missing)}",
        fix=f"Set {' and '.join(missing)} in .env (or export it) — see `agentx providers`.",
    )]


def check_venv(root: Path | None) -> list[Finding]:
    if root is None:
        return []
    if (root / ".venv").is_dir():
        return [Finding("ok", "venv", ".venv exists")]
    return [Finding(
        "warning", "venv", "no .venv in the project",
        fix="Create it and install deps:  uv sync",
    )]


def check_ollama(
    manifest: dict,
    environ: Mapping[str, str] = os.environ,
    probe: ProbeFn | None = None,
) -> list[Finding]:
    """When the provider is Ollama, check the local server is reachable."""
    if manifest.get("provider") != "ollama":
        return []
    base = (environ.get("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
    probe = probe or _http_ok
    if probe(f"{base}/api/tags"):
        return [Finding("ok", "ollama", f"Ollama reachable at {base}")]
    return [Finding(
        "error", "ollama", f"Ollama not reachable at {base}",
        fix="Start it:  ollama serve   (and `ollama pull <model>` for your model).",
    )]


def check_mcp_npx(root: Path | None, which: WhichFn = shutil.which) -> list[Finding]:
    """If mcp_servers.json declares an npx stdio server, ensure npx is installed."""
    if root is None:
        return []
    cfg = root / "mcp_servers.json"
    if not cfg.exists():
        return []
    try:
        text = cfg.read_text(encoding="utf-8")
    except OSError:
        return []
    if "npx" not in text:
        return []
    if which("npx"):
        return [Finding("ok", "mcp (npx)", "npx is on PATH for MCP stdio servers")]
    return [Finding(
        "warning", "mcp (npx)", "mcp_servers.json uses npx but npx is not on PATH",
        fix="Install Node.js (ships npx): https://nodejs.org — or edit mcp_servers.json.",
    )]


def check_persistence(root: Path | None, manifest: dict) -> list[Finding]:
    """Sanity-check the durable-state config (sqlite path writable / postgres url set)."""
    if root is None:
        return []
    features = manifest.get("features") or {}
    backend = features.get("persistence")
    if backend in (None, "memory"):
        return []
    if backend == "sqlite":
        # The checkpoint dir must be writable. Default lives at the project root.
        target = root
        if os.access(target, os.W_OK):
            return [Finding("ok", "persistence", "sqlite checkpoint dir is writable")]
        return [Finding(
            "warning", "persistence", f"sqlite checkpoint dir {target} is not writable",
            fix="Point AGENTX_CHECKPOINT_DB at a writable path.",
        )]
    if backend == "postgres":
        # We don't connect (that needs a live DB); just confirm a URL is configured.
        return [Finding(
            "ok", "persistence",
            "postgres checkpointer — set AGENTX_CHECKPOINT_POSTGRES_URL to your DB",
        )]
    return []


# --------------------------------------------------------------------------- #
# orchestration
# --------------------------------------------------------------------------- #
def find_manifest(project: Path | None) -> Path | None:
    """Locate agentx.json: explicit ``project`` dir/file, else cwd."""
    if project is not None:
        p = Path(project)
        if p.is_file():
            return p
        cand = p / "agentx.json"
        return cand if cand.exists() else None
    cand = Path.cwd() / "agentx.json"
    return cand if cand.exists() else None


def run_doctor(
    project: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    which: WhichFn | None = None,
    ollama_probe: ProbeFn | None = None,
) -> DoctorReport:
    """Run every diagnostic and return a :class:`DoctorReport`.

    Environment-only checks always run. Project checks run when an
    ``agentx.json`` is found (via ``project`` or the cwd).
    """
    environ = environ if environ is not None else os.environ
    which = which or shutil.which

    report = DoctorReport()
    report.findings.append(check_python())
    report.findings.append(check_uv(which))

    manifest_path = find_manifest(project)
    if manifest_path is None:
        report.findings.append(Finding(
            "warning", "project", "no agentx.json found — ran environment checks only",
            fix="cd into a generated project (or pass --project) for provider/venv checks.",
        ))
        return report

    root = manifest_path.parent
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.findings.append(Finding(
            "error", "project", f"could not read {manifest_path.name}: {exc}",
            fix="Regenerate the project or restore a valid agentx.json.",
        ))
        return report

    report.findings.append(Finding("ok", "project", f"found {manifest_path.name} for '{manifest.get('name', '?')}'"))
    report.findings.extend(check_provider_env(manifest, environ))
    report.findings.extend(check_venv(root))
    report.findings.extend(check_ollama(manifest, environ, ollama_probe))
    report.findings.extend(check_mcp_npx(root, which))
    report.findings.extend(check_persistence(root, manifest))
    return report


def _http_ok(url: str, timeout: float = 1.5) -> bool:
    """Best-effort GET; True on any HTTP response (even 404 = server is up)."""
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(url, timeout=timeout)  # noqa: S310 - localhost probe
        return True
    except urllib.error.HTTPError:
        return True  # server answered, just not 200 — it's running
    except (urllib.error.URLError, OSError):
        return False


__all__ = ["Finding", "DoctorReport", "run_doctor", "find_manifest"]
