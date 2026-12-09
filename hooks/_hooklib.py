"""Shared helpers for the acceptance-optimizer hooks (stdlib only, imported by the hook scripts).

Nothing here writes to stdout except emit(), which prints one hook JSON object.
"""
import json
import os
import sys

# subprocess, tempfile, hashlib and signal are imported where used: together they cost ~10 ms at start-up,
# and most hook calls never need them.

HERE = os.path.dirname(os.path.abspath(__file__))
OFF = ("0", "off", "false", "no")


def disabled():
    return os.environ.get("ACCEPT_OPTIMIZER_HOOKS", "1").strip().lower() in OFF


def strict():
    return os.environ.get("ACCEPT_OPTIMIZER_STRICT", "").strip().lower() in ("1", "on", "true", "yes")


def read_event():
    data = json.loads(sys.stdin.read() or "{}")
    return data if isinstance(data, dict) else {}


def emit(event, context):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}))


def find_root(start):
    """(directory holding accept.json, or None; project root). Walks up to the repository root (.git)."""
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, "accept.json")):
            return d, d
        if os.path.exists(os.path.join(d, ".git")):
            return None, d
        parent = os.path.dirname(d)
        if parent == d:
            return None, None
        d = parent


def accept_path():
    """The `accept` CLI: $ACCEPT_OPTIMIZER_ACCEPT, else the plugin's bin/accept."""
    p = os.environ.get("ACCEPT_OPTIMIZER_ACCEPT")
    if p:
        return p
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if root and os.path.isfile(os.path.join(root, "bin", "accept")):
        return os.path.join(root, "bin", "accept")
    return os.path.join(os.path.dirname(HERE), "bin", "accept")


def run_accept(args, cwd, timeout):
    """Run `accept ARGS` in cwd. Returns (exit code, stdout) or None on any failure or timeout.
    stderr is discarded; on timeout the whole process group is killed."""
    import signal
    import subprocess
    exe = accept_path()
    if not os.path.isfile(exe):
        return None
    argv = [exe, *args] if os.access(exe, os.X_OK) else [sys.executable, exe, *args]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    except Exception:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:  # no process groups (Windows) or already gone
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.communicate(timeout=1)
        except Exception:
            pass
        return None
    try:
        return proc.returncode, out.decode("utf-8", "replace")
    except Exception:
        return None


def timeout_s(default):
    try:
        return max(0.1, float(os.environ.get("ACCEPT_OPTIMIZER_HOOK_TIMEOUT", default)))
    except ValueError:
        return default


# ------------------------------------------------------------ once-a-day stamps

def _stamp_file(project):
    """.accept/hook-stamps.json when the project already has .accept/ (never created here), else a
    per-project file in the plugin data directory or the user's cache directory."""
    import hashlib
    local = os.path.join(project, ".accept")
    if os.path.isdir(local):
        return os.path.join(local, "hook-stamps.json")
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "acceptance-optimizer")
    tag = hashlib.sha1(os.path.abspath(project).encode()).hexdigest()[:16]
    return os.path.join(base, f"hook-stamps-{tag}.json")


def once_today(project, key):
    """True the first time `key` is seen for this project today, and records it. On any error, True
    without recording: better a repeated line than a lost one."""
    import hashlib
    import tempfile
    import time
    today = time.strftime("%Y-%m-%d")
    digest = hashlib.sha1(key.encode()).hexdigest()[:12]
    path = _stamp_file(project)
    try:
        with open(path) as fh:
            data = json.load(fh)
        seen = data.get("seen", []) if isinstance(data, dict) and data.get("day") == today else []
    except Exception:
        seen = []
    if digest in seen:
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".hook-stamps.")
        with os.fdopen(fd, "w") as fh:
            json.dump({"day": today, "seen": (seen + [digest])[-50:]}, fh)
        os.replace(tmp, path)
    except Exception:
        pass
    return True
