"""Tests for agentx.loop.scaffold — generate a loop project and compile it."""
from __future__ import annotations

import py_compile

from agentx.loop import LoopConfig
from agentx.loop.scaffold import scaffold_loop, to_pkg, to_slug


def test_slug_and_pkg():
    assert to_slug("My Cool Loop") == "my-cool-loop"
    assert to_pkg("My Cool Loop") == "my_cool_loop"


def test_scaffold_generates_full_tree(tmp_path):
    result = scaffold_loop(pattern="equity-research", name="demo loop", output_dir=tmp_path / "demo", overwrite=True)
    root = tmp_path / "demo"
    for rel in ("LOOP.md", ".env.example", "pyproject.toml", ".loop/config.yaml",
                "src/demo_loop/loop.py", "src/demo_loop/tools.py", "prompts/maker.md",
                "tests/test_loop.py"):
        assert (root / rel).exists(), rel
    assert (root / "artifacts" / ".gitkeep").exists()
    assert len(result["files"]) == 15


def test_generated_python_compiles(tmp_path):
    scaffold_loop(pattern="equity-research", name="demo", output_dir=tmp_path / "demo", overwrite=True)
    for py in (tmp_path / "demo" / "src" / "demo").glob("*.py"):
        py_compile.compile(str(py), doraise=True)


def test_generated_loop_md_parses_back(tmp_path):
    scaffold_loop(pattern=None, name="plain loop", output_dir=tmp_path / "p", overwrite=True)
    cfg = LoopConfig.from_loop_md(str(tmp_path / "p" / "LOOP.md"))
    assert cfg.name == "plain loop"
    assert cfg.resolved_maker != cfg.resolved_checker


def test_scaffold_no_unrendered_jinja(tmp_path):
    scaffold_loop(pattern="daily-triage", name="triage bot", output_dir=tmp_path / "t", overwrite=True)
    for f in (tmp_path / "t").rglob("*"):
        if f.is_file():
            assert "{{" not in f.read_text(encoding="utf-8"), f


def test_scaffold_refuses_nonempty_without_overwrite(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "keep.txt").write_text("hi")
    import pytest

    with pytest.raises(FileExistsError):
        scaffold_loop(name="x", output_dir=tmp_path / "x", overwrite=False)
