"""Emit deployment config for a loop: GitHub Actions, cron, or Docker.

These write (or return) ready-to-use config that runs ``agentx loop run`` on a
schedule/trigger — the recommended way to operate a loop unattended, rather than
holding a scheduler process open in-band.
"""
from __future__ import annotations

from pathlib import Path

from .config import LoopConfig

_DEFAULT_CRON = "0 9 * * 1-5"


def _github_actions(cfg: LoopConfig) -> str:
    schedule = cfg.schedule or _DEFAULT_CRON
    return f"""\
name: {cfg.name}
on:
  schedule:
    - cron: "{schedule}"
  workflow_dispatch: {{}}
jobs:
  loop:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync
      - run: uv run agentx loop run
        env:
          # Add the provider + tool credentials your loop needs, e.g.:
          ANTHROPIC_API_KEY: ${{{{ secrets.ANTHROPIC_API_KEY }}}}
          OPENAI_API_KEY: ${{{{ secrets.OPENAI_API_KEY }}}}
"""


def _cron(cfg: LoopConfig) -> str:
    schedule = cfg.schedule or _DEFAULT_CRON
    return (
        f"# crontab entry for the '{cfg.name}' loop\n"
        f"{schedule} cd /path/to/{cfg.name} && uv run agentx loop run >> .loop/cron.log 2>&1\n"
    )


def _docker(cfg: LoopConfig) -> str:
    return f"""\
# Dockerfile for the '{cfg.name}' loop
FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir uv && uv sync --frozen || uv sync
# Provide credentials at run time via -e / --env-file.
ENTRYPOINT ["uv", "run", "agentx", "loop", "run"]
"""


_TARGETS = {
    "github-actions": (_github_actions, ".github/workflows/loop.yml"),
    "cron": (_cron, None),
    "docker": (_docker, "Dockerfile.loop"),
}


def emit_deploy(target: str, config: LoopConfig | None = None, loop_md: str = "LOOP.md", write: bool = True) -> dict:
    """Render deployment config for ``target``; write it to disk when ``write``.

    ``cron`` is printed only (no file). Returns ``{"target", "content", "path"}``.
    """
    if target not in _TARGETS:
        raise ValueError(f"Unknown target {target!r}; choose from {list(_TARGETS)}")
    if config is None:
        config = LoopConfig.from_loop_md(loop_md)

    render, rel_path = _TARGETS[target]
    content = render(config)
    written: str | None = None
    if write and rel_path:
        out = Path(rel_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding="utf-8")
        written = str(out)
    return {"target": target, "content": content, "path": written}
