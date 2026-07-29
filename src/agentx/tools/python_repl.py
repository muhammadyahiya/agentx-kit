"""A Python code-execution tool — ``run_python`` — for agent tool-calling.

**Safety note:** this runs arbitrary Python in a *fresh subprocess*
(``python -I -S``, isolated mode with a stripped environment and a scratch
working directory). That is process isolation, not a security sandbox — there
is no seccomp/container/network-deny boundary here, so a determined script can
still read the filesystem or make network calls from within the subprocess.
Only enable this tool for trusted users, or behind an additional OS-level
sandbox (a container, gVisor, firejail, etc.) for untrusted input.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 8000


def _limit_resources(timeout: float):
    """Best-effort ``RLIMIT`` guard (POSIX only) against runaway CPU/memory.

    Belt-and-suspenders alongside the wall-clock ``timeout`` passed to
    ``subprocess.run`` — a CPU limit can trigger before a slow-but-not-hung
    process would otherwise be killed, and the address-space cap guards
    against an OOM before the timeout fires.
    """
    def _set():
        try:
            import resource

            cpu_seconds = max(1, int(timeout) + 1)
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        except Exception:  # noqa: BLE001 - best-effort only, never block execution
            pass

    return _set


def run_python(code: str, timeout: float = 5.0) -> dict:
    """Execute ``code`` in a fresh, isolated Python subprocess and return its output.

    Args:
        code: Python source to run via ``python -c``.
        timeout: Wall-clock seconds before the subprocess is killed.

    The subprocess is started with ``-I -S`` (isolated mode, no site
    customization), a stripped environment (only ``PATH`` is forwarded — parent
    secrets in env vars are not inherited), and a scratch temp directory as its
    cwd (removed afterwards). Returns ``{"ok": False, "error": ...}`` on a
    timeout or launch failure instead of raising; a non-zero exit code from the
    executed code is reported via ``returncode``/``stderr`` with ``ok: False``
    rather than raising.
    """
    if not code or not isinstance(code, str):
        return {"ok": False, "error": "code must be a non-empty string"}

    with tempfile.TemporaryDirectory(prefix="agentx-pyrepl-") as scratch_dir:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-c", code],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=scratch_dir,
                env={"PATH": os.environ.get("PATH", "")},
                preexec_fn=_limit_resources(timeout) if os.name == "posix" else None,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"timed out after {timeout}s"}
        except OSError as exc:
            return {"ok": False, "error": f"failed to launch interpreter: {exc}"}
        except Exception as exc:  # noqa: BLE001
            logger.warning("run_python unexpected error: %s", exc)
            return {"ok": False, "error": f"run_python error: {exc}"}

    return {
        "ok": proc.returncode == 0,
        "stdout": proc.stdout[:_MAX_OUTPUT_CHARS],
        "stderr": proc.stderr[:_MAX_OUTPUT_CHARS],
        "returncode": proc.returncode,
    }
