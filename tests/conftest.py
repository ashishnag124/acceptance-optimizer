import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# The tests load bin/accept, bin/accept-eval and the hooks as modules; never leave a __pycache__ in the plugin.
sys.dont_write_bytecode = True

ACCEPT = Path(__file__).resolve().parent.parent / "bin" / "accept"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def load_accept():
    """bin/accept as a module (it has no .py suffix)."""
    loader = importlib.machinery.SourceFileLoader("accept_cli", str(ACCEPT))
    spec = importlib.util.spec_from_loader("accept_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Repo:
    def __init__(self, path):
        self.path = path
        self.env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_BASE_REF", "GIT_DIR", "GIT_WORK_TREE")}
        self.env.update(GIT_ENV)
        self.git("init", "-q", "-b", "main")

    def git(self, *args, check=True):
        out = subprocess.run(["git", *args], cwd=self.path, env=self.env, capture_output=True, text=True)
        if check and out.returncode:
            raise RuntimeError(out.stderr)
        return out.stdout

    def write(self, rel, text="x\n", mode=None):
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if mode:
            p.chmod(mode)
        return p

    def commit(self, msg="c", *files):
        self.git("add", "-A", *files)
        self.git("commit", "-q", "--allow-empty", "-m", msg)

    def accept(self, *args, timeout=60, cwd=None):
        return subprocess.run([sys.executable, str(ACCEPT), *args], cwd=cwd or self.path, env=self.env,
                              capture_output=True, text=True, timeout=timeout)

    def manifest(self, items, **settings):
        s = {"lanes": 4, "eval_lanes": 2, "default_timeout_s": 30, "always_full": ["accept.json", "package-lock.json"],
             "ignore": ["**/*.md", ".accept/**"], "inconclusive_patterns": ["usage limit", "rate limit", "error_max_turns"],
             "locks": {}}
        s.update(settings)
        self.write("accept.json", json.dumps({"version": 1, "settings": s, "budgets": {"routine_s": 300, "full_s": 900, "full_usd": 5},
                                              "items": items}, indent=1))

    def last(self):
        return json.loads((self.path / ".accept" / "last" / "result.json").read_text())

    def history(self):
        return [json.loads(x) for x in (self.path / ".accept" / "history.jsonl").read_text().splitlines()]


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "proj").mkdir()
    return Repo(tmp_path / "proj")


@pytest.fixture(scope="session")
def mod():
    return load_accept()


PLUGIN = Path(__file__).resolve().parent.parent
SHIPPED_CODE_DIRS = ("bin", "hooks", "scripts")


def pytest_sessionstart(session):
    for d in SHIPPED_CODE_DIRS:  # a stale cache from an earlier tool must not fail this run
        import shutil
        shutil.rmtree(PLUGIN / d / "__pycache__", ignore_errors=True)


def pytest_sessionfinish(session, exitstatus):
    """Nothing the tests run (the CLI, the hooks, the site build) may leave bytecode in the plugin's code dirs."""
    left = [f"{d}/__pycache__" for d in SHIPPED_CODE_DIRS if (PLUGIN / d / "__pycache__").exists()]
    if left:
        print(f"\nFAIL: bytecode left in the plugin: {', '.join(left)}")
        session.exitstatus = 1
