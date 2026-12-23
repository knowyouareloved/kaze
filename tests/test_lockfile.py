"""HQ motion 7 (day 17): CI installs from uv.lock. `uv sync --locked` in CI is
the real check; this one catches the obvious slip earlier, offline: a
dependency in pyproject.toml that the lockfile doesn't have."""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _name(req: str) -> str:
    return re.split(r"[<>=!~;\[ ]", req, maxsplit=1)[0].strip().lower().replace("_", "-")


def test_every_dependency_is_locked():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = {_name(r) for r in project["dependencies"]}
    for extra in project.get("optional-dependencies", {}).values():
        wanted |= {_name(r) for r in extra}
    locked = set(re.findall(r'^name = "([^"]+)"$', (ROOT / "uv.lock").read_text(encoding="utf-8"), re.M))
    assert wanted - locked == set()


def test_ci_installs_from_the_lock():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "uv sync --locked" in ci and "uv run --locked" in ci
    assert "pip install -e" not in ci
