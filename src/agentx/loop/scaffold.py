"""``scaffold_loop`` — generate a small, self-contained loop project.

Renders the ``templates/`` tree with Jinja2 (its own environment, so it is
independent of the main project scaffolder) into ``<output>/<slug>/``. The
result is a runnable loop: fill in ``tools.py`` (evidence), tweak the prompts,
add credentials to ``.env``, then ``agentx loop run``.
"""
from __future__ import annotations

import re
from pathlib import Path

_TEMPLATES_DIR = Path(__file__).parent / "templates"

# (template path under templates/, output path with {pkg} placeholder)
_FILES: tuple[tuple[str, str], ...] = (
    ("LOOP.md.j2", "LOOP.md"),
    ("env.example.j2", ".env.example"),
    ("README.md.j2", "README.md"),
    ("pyproject.toml.j2", "pyproject.toml"),
    ("config.yaml.j2", ".loop/config.yaml"),
    ("pkg/__init__.py.j2", "src/{pkg}/__init__.py"),
    ("pkg/config.py.j2", "src/{pkg}/config.py"),
    ("pkg/tools.py.j2", "src/{pkg}/tools.py"),
    ("pkg/agents.py.j2", "src/{pkg}/agents.py"),
    ("pkg/loop.py.j2", "src/{pkg}/loop.py"),
    ("pkg/cli.py.j2", "src/{pkg}/cli.py"),
    ("prompts/triage.md.j2", "prompts/triage.md"),
    ("prompts/maker.md.j2", "prompts/maker.md"),
    ("prompts/checker.md.j2", "prompts/checker.md"),
    ("tests/test_loop.py.j2", "tests/test_loop.py"),
)


def to_slug(name: str) -> str:
    return re.sub(r"[^0-9a-zA-Z]+", "-", name.strip().lower()).strip("-") or "loop"


def to_pkg(name: str) -> str:
    return re.sub(r"[^0-9a-zA-Z]+", "_", name.strip().lower()).strip("_") or "loop"


def _env():
    from jinja2 import Environment, FileSystemLoader, StrictUndefined

    return Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        undefined=StrictUndefined,
    )


def _prompt_missing(name, pattern, trigger, schedule, maker_model, checker_model, autonomy_tier):
    """Fill missing values interactively via questionary (matches the main wizard)."""
    import questionary

    from .patterns import PATTERN_NAMES

    questionary.print("🔁  New loop\n", style="bold fg:cyan")
    name = name or questionary.text("Loop name:", default="my-loop").ask()
    if pattern is None:
        pattern = questionary.select(
            "Pattern:", choices=["(none / custom)", *PATTERN_NAMES], default="(none / custom)"
        ).ask()
        pattern = None if pattern == "(none / custom)" else pattern
    trigger = trigger or questionary.select(
        "Trigger:", choices=["manual", "cron", "webhook", "watch"], default="manual"
    ).ask()
    if trigger == "cron" and not schedule:
        schedule = questionary.text("Cron schedule:", default="0 9 * * 1-5").ask()
    autonomy_tier = autonomy_tier or questionary.select(
        "Autonomy tier:", choices=["L1", "L2", "L3"], default="L2"
    ).ask()
    return name, pattern, trigger, schedule, maker_model, checker_model, autonomy_tier


def scaffold_loop(
    pattern: str | None = None,
    name: str | None = None,
    trigger: str = "manual",
    schedule: str | None = None,
    maker_model: str = "claude-sonnet-4-6",
    checker_model: str = "claude-haiku-4-5",
    autonomy_tier: str = "L2",
    purpose: str = "",
    interactive: bool = False,
    output_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict:
    """Generate a loop project; return ``{"target_dir", "files"}``."""
    if interactive:
        name, pattern, trigger, schedule, maker_model, checker_model, autonomy_tier = _prompt_missing(
            name, pattern, trigger, schedule, maker_model, checker_model, autonomy_tier
        )
    name = name or "my-loop"
    slug, pkg = to_slug(name), to_pkg(name)
    ctx = {
        "name": name,
        "slug": slug,
        "pkg": pkg,
        "pattern": pattern,
        "purpose": purpose or (f"Run the {pattern} loop." if pattern else "Describe what this loop does."),
        "trigger": trigger,
        "schedule": schedule,
        "maker_model": maker_model,
        "checker_model": checker_model,
        "autonomy_tier": autonomy_tier,
        "max_attempts": 3,
        "min_verifier_score": 80,
        "max_tokens_per_run": 120000,
        "pause_at_budget_pct": 80,
    }

    root = Path(output_dir).expanduser() if output_dir else Path.cwd() / slug
    if root.exists() and any(root.iterdir()) and not overwrite:
        raise FileExistsError(f"{root} exists and is not empty (pass overwrite=True)")

    env = _env()
    written: list[str] = []
    for template_name, out_rel in _FILES:
        out_rel = out_rel.format(pkg=pkg)
        out_path = root / out_rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(env.get_template(template_name).render(**ctx), encoding="utf-8")
        written.append(out_rel)

    # Empty dirs that carry no template.
    (root / "artifacts").mkdir(exist_ok=True)
    (root / "artifacts" / ".gitkeep").write_text("", encoding="utf-8")

    return {"target_dir": str(root), "files": written}
