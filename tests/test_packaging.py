"""Tests for the plugin manifests, the skill, templates and install.sh."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SH = shutil.which("dash") or "sh"  # run shell scripts under a strict POSIX shell when available


# ------------------------------------------------------------ manifests

def test_plugin_manifest():
    m = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", m["name"])
    assert m["version"] and m["description"] and m["author"]["name"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", m["version"])
    assert m["homepage"] == "https://acceptance-optimizer.launchpa.dev"
    # Component directories are found by default location; nothing to point at.
    for key in ("commands", "agents", "skills", "hooks"):
        assert key not in m


def test_marketplace_lists_this_repo_as_the_plugin():
    mk = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert mk["name"] and mk["owner"]["name"]
    [entry] = mk["plugins"]
    assert entry["name"] == plugin["name"]  # entry name and manifest name must match
    assert entry["source"] == "./"
    assert "version" not in entry  # plugin.json carries it; a second copy only drifts


def test_no_placeholder_repository_links():
    # Nothing we ship points at a GitHub repository that does not exist.
    for p in [*(ROOT / ".claude-plugin").iterdir(), *(ROOT / "templates").rglob("*"), ROOT / "install.sh"]:
        if p.is_file():
            text = p.read_text()
            assert "OWNER/" not in text and "github.com/" not in text, p


@pytest.mark.skipif(not shutil.which("claude"), reason="claude CLI not installed")
def test_claude_plugin_validate():
    p = subprocess.run(["claude", "plugin", "validate", str(ROOT)], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Validation passed" in p.stdout


def test_license_is_mit():
    assert (ROOT / "LICENSE").read_text().startswith("MIT License")


# ------------------------------------------------------------ skill

def skill():
    text = (ROOT / "skills" / "acceptance" / "SKILL.md").read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md must start with frontmatter"
    fields = dict(line.split(":", 1) for line in m.group(1).splitlines())
    return text, {k.strip(): v.strip() for k, v in fields.items()}


def test_skill_frontmatter_is_portable():
    text, fm = skill()
    assert set(fm) == {"name", "description"}
    assert fm["name"] == "acceptance"
    assert len(fm["description"]) <= 1024


def test_skill_is_short_and_frugal_rules_come_first():
    text, _ = skill()
    assert len(text.splitlines()) < 500
    headings = re.findall(r"^## (.+)$", text, re.M)
    assert headings[0].lower().startswith("token rules")
    assert "acceptance-evaluator" in text and "accept eval" in text


# ------------------------------------------------------------ templates

def test_workflow_template():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / "templates" / "github" / "accept.yml").read_text())
    on = wf.get("on", wf.get(True))  # PyYAML reads a bare `on` key as True
    assert "pull_request" in on and "schedule" in on
    assert "paths" not in (on["pull_request"] or {})  # path-filtered required checks stay Pending
    runs = {name: " ".join(s.get("run", "") for s in job["steps"]) for name, job in wf["jobs"].items()}
    assert "accept check" in runs["check"]
    assert "accept run --tier gate" in runs["gate"]
    assert "accept run --tier scheduled" in runs["scheduled"]
    assert "accept eval" in runs["eval"] and "--min-score" in runs["eval"] and "GITHUB_STEP_SUMMARY" in runs["eval"]


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


@pytest.fixture
def target(tmp_path):
    r = tmp_path / "target"
    r.mkdir()
    git(r, "init", "-q")
    (r / "src").mkdir()
    (r / "src" / "app.py").write_text("x = 1\n")
    return r


def install(target, *args):
    p = subprocess.run([SH, str(ROOT / "install.sh"), *args, str(target)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def test_pre_push_hook_runs_accept_check(target):
    assert install(target, "--hook")[0] == 0
    hook = target / ".git" / "hooks" / "pre-push"
    assert os.access(hook, os.X_OK)
    # No accept.json yet: nothing to check, push allowed.
    assert subprocess.run([SH, str(hook)], cwd=target, capture_output=True).returncode == 0
    (target / "accept.json").write_text(json.dumps({"version": 1, "settings": {}, "items": []}))
    assert subprocess.run([SH, str(hook)], cwd=target, capture_output=True).returncode == 0
    (target / "e2e").mkdir()
    (target / "e2e" / "checkout.spec.ts").write_text("page.goto('/')")
    p = subprocess.run([SH, str(hook)], cwd=target, capture_output=True, text=True)
    assert p.returncode == 1
    assert "e2e/checkout.spec.ts" in p.stdout


def test_pre_push_hook_skips_when_accept_missing(target):
    shutil.copy(ROOT / "templates" / "pre-push", target / "pre-push")
    (target / "accept.json").write_text("{}")
    p = subprocess.run([SH, "pre-push"], cwd=target, capture_output=True, text=True,
                       env=dict(os.environ, PATH="/usr/bin:/bin"))
    assert p.returncode == 0 and "accept not found" in p.stderr


# ------------------------------------------------------------ install.sh

def test_install_copies_cli_and_is_idempotent(target):
    code, out = install(target)
    assert code == 0, out
    accept = target / "scripts" / "accept"
    assert os.access(accept, os.X_OK)
    assert accept.read_bytes() == (ROOT / "bin" / "accept").read_bytes()
    if (ROOT / "bin" / "accept-eval").exists():
        assert (target / "scripts" / "accept-eval").read_bytes() == (ROOT / "bin" / "accept-eval").read_bytes()
        # `accept eval` finds accept-eval beside the copied accept.
        p = subprocess.run([sys.executable, str(accept), "eval", "--json"], cwd=target, capture_output=True, text=True)
        assert p.returncode == 0 and "score" in json.loads(p.stdout), p.stderr
        assert not (target / "scripts" / "__pycache__").exists()   # nothing written next to the CLI
    assert (target / "scripts" / "accept-wire").read_bytes() == (ROOT / "bin" / "accept-wire").read_bytes()
    # `accept wire` finds accept-wire beside the copied accept (no templates there: it says so)
    p = subprocess.run([sys.executable, str(accept), "wire", "--json"], cwd=target, capture_output=True, text=True)
    assert p.returncode == 2 and "no accept.json" in p.stderr, p.stderr
    # The copied CLI runs in the target target.
    p = subprocess.run([sys.executable, str(accept), "scan"], cwd=target, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    code, out = install(target)
    assert code == 0 and "installed" not in out and "unchanged  scripts/accept" in out


def test_install_all_options(target):
    code, out = install(target, "--all", "--skill", ".agents/skills")
    assert code == 0, out
    assert (target / ".github" / "workflows" / "accept.yml").is_file()
    assert (target / ".git" / "hooks" / "pre-push").is_file()
    for sk in ("acceptance", "accept-setup"):
        assert (target / ".agents" / "skills" / sk / "SKILL.md").read_text() == (ROOT / "skills" / sk / "SKILL.md").read_text()
    agents = (target / "AGENTS.md").read_text()
    assert agents.count("## Acceptance testing") == 1
    snapshot = {p: p.read_bytes() for p in target.rglob("*") if p.is_file() and ".git/objects" not in str(p)}
    code, out = install(target, "--all", "--skill", ".agents/skills")
    assert code == 0 and "installed" not in out and "appended" not in out
    assert {p: p.read_bytes() for p in snapshot} == snapshot


def test_install_never_overwrites_without_force(target):
    (target / "scripts").mkdir()
    (target / "scripts" / "accept").write_text("# my own script\n")
    (target / ".github" / "workflows").mkdir(parents=True)
    (target / ".github" / "workflows" / "accept.yml").write_text("name: mine\n")
    code, out = install(target, "--workflow")
    assert code == 1
    assert "skipped    scripts/accept" in out and "skipped    .github/workflows/accept.yml" in out
    assert (target / "scripts" / "accept").read_text() == "# my own script\n"
    assert (target / ".github" / "workflows" / "accept.yml").read_text() == "name: mine\n"
    code, out = install(target, "--workflow", "--force")
    assert code == 0 and "replaced   scripts/accept" in out
    assert (target / "scripts" / "accept").read_bytes() == (ROOT / "bin" / "accept").read_bytes()


def test_install_custom_bin_dir_rewrites_templates(target):
    code, out = install(target, "--bin-dir", "tools", "--workflow", "--hook")
    assert code == 0, out
    assert (target / "tools" / "accept").is_file()
    wf = (target / ".github" / "workflows" / "accept.yml").read_text()
    assert "tools/accept check" in wf and "scripts/accept" not in wf
    assert "tools/accept" in (target / ".git" / "hooks" / "pre-push").read_text()


def test_install_hook_outside_git_repo(tmp_path):
    code, out = install(tmp_path, "--hook")
    assert code == 1 and "not a git repository" in out
    assert (tmp_path / "scripts" / "accept").is_file()


def test_install_rejects_unknown_option(target):
    assert install(target, "--bogus")[0] == 2


def test_readme_documents_every_cli_option():
    readme = (ROOT / "README.md").read_text()
    for cmd in (["bin/accept", "run"], ["bin/accept", "select"], ["bin/accept", "plan"], ["bin/accept-eval"],
                ["bin/accept", "status"], ["bin/accept", "register"], ["bin/accept", "learn"], ["bin/accept", "tune"],
                ["bin/accept", "gate"], ["bin/accept-wire"]):
        p = subprocess.run([sys.executable, str(ROOT / cmd[0]), *cmd[1:], "--help"], capture_output=True, text=True)
        opts = set(re.findall(r"(--[a-z][a-z-]+)", p.stdout)) - {"--help"}
        assert opts, p.stderr
        missing = sorted(o for o in opts if f"`{o}" not in readme)
        assert not missing, f"{' '.join(cmd)}: options not in README.md: {missing}"


# ------------------------------------------------------------ distribution site and bootstrap

SITE_URL = "https://acceptance-optimizer.launchpa.dev"
PAGES = ["index.html", "install.html", "how-it-works.html", "setup.html", "reference.html", "faq.html", "404.html"]
SITE_FILES = {*PAGES, "styles.css", "site.js", "install.sh", "VERSION", "marketplace.json",
              "acceptance-optimizer.tgz", "acceptance-optimizer.tgz.sha256",
              "acceptance-optimizer.zip", "acceptance-optimizer.zip.sha256"}
BASH = shutil.which("bash")
needs_bash_curl = pytest.mark.skipif(not (BASH and shutil.which("curl") and shutil.which("tar")),
                                     reason="bash, curl and tar are needed to run the bootstrap")


def build_site(out, root=ROOT, **extra):
    """Run scripts/build-site.sh into OUT; SITE_URL and PREVIEW_IMAGE come only from EXTRA."""
    env = {k: v for k, v in os.environ.items() if k not in ("SITE_URL", "PREVIEW_IMAGE")}
    env.update(SOURCE_DATE_EPOCH="1765000000", **extra)
    p = subprocess.run(["sh", str(root / "scripts" / "build-site.sh"), "--out", str(out)],
                       capture_output=True, text=True, env=env, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp("site")
    (base / "build.log").write_text(build_site(base / "site"))
    return base / "site"


def tgz_names(path):
    import tarfile
    with tarfile.open(path) as t:
        return t.getnames()


def test_build_site_produces_every_file(site):
    assert {p.name for p in site.iterdir()} == SITE_FILES
    for name in SITE_FILES:
        assert name in (site.parent / "build.log").read_text()  # the build prints its file list
    version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
    assert (site / "VERSION").read_text() == version + "\n"
    assert os.access(site / "install.sh", os.X_OK)


def test_tgz_has_one_top_dir_and_the_plugin(site):
    names = tgz_names(site / "acceptance-optimizer.tgz")
    assert {n.split("/")[0] for n in names} == {"acceptance-optimizer"}
    for required in ("bin/accept", "bin/accept-eval", "bin/accept-wire", ".claude-plugin/plugin.json",
                     ".claude-plugin/marketplace.json", "hooks/hooks.json", "hooks/_hooklib.py", "hooks/session_start.py",
                     "hooks/new_acceptance_test.py", "hooks/broad_run_reminder.py", "skills/acceptance/SKILL.md",
                     "skills/accept-setup/SKILL.md", "agents/acceptance-evaluator.md", "templates/pre-push",
                     "templates/github/accept.yml", "install.sh", "README.md", "LICENSE"):
        assert f"acceptance-optimizer/{required}" in names, required
    for n in names:
        parts = n.split("/")
        assert not {".git", "__pycache__", ".accept", ".pytest_cache"} & set(parts), n
        assert len(parts) < 2 or parts[1] not in ("dist", "site"), n
    import tarfile
    with tarfile.open(site / "acceptance-optimizer.tgz") as t:
        assert t.getmember("acceptance-optimizer/bin/accept").mode & 0o111
        assert {m.uid for m in t.getmembers()} == {0}


def test_checksums_match(site):
    import hashlib
    for name in ("acceptance-optimizer.tgz", "acceptance-optimizer.zip"):
        digest = hashlib.sha256((site / name).read_bytes()).hexdigest()
        assert (site / f"{name}.sha256").read_text() == f"{digest}  {name}\n"
    tgz_digest = hashlib.sha256((site / "acceptance-optimizer.tgz").read_bytes()).hexdigest()
    assert tgz_digest in (site / "install.html").read_text()


def test_zip_matches_tgz(site):
    import zipfile
    with zipfile.ZipFile(site / "acceptance-optimizer.zip") as z:
        znames = {n.rstrip("/") for n in z.namelist()}
        assert (z.getinfo("acceptance-optimizer/bin/accept").external_attr >> 16) & 0o111
    assert znames == {n.rstrip("/") for n in tgz_names(site / "acceptance-optimizer.tgz")}


def test_hosted_marketplace_uses_a_pinned_archive(site):
    import hashlib
    mk = json.loads((site / "marketplace.json").read_text())
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    [entry] = mk["plugins"]
    assert mk["name"] == entry["name"] == plugin["name"]
    assert entry["version"] == plugin["version"]
    src = entry["source"]
    assert src["source"] == "archive"  # a URL marketplace cannot use relative paths; archive needs no git host
    assert src["url"] == f"{SITE_URL}/acceptance-optimizer.zip"
    assert src["sha256"] == hashlib.sha256((site / "acceptance-optimizer.zip").read_bytes()).hexdigest()


@pytest.mark.skipif(not shutil.which("claude"), reason="claude CLI not installed")
def test_hosted_marketplace_validates(site):
    p = subprocess.run(["claude", "plugin", "validate", str(site / "marketplace.json")],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "Validation passed" in p.stdout, p.stdout + p.stderr


def test_build_is_deterministic(site, tmp_path):
    build_site(tmp_path / "again")
    for name in SITE_FILES:
        assert (tmp_path / "again" / name).read_bytes() == (site / name).read_bytes(), name


def test_build_substitutes_site_url_and_preview_image(site, tmp_path):
    for name in PAGES:
        html = (site / name).read_text()
        assert "og:image" not in html and "summary_large_image" not in html, name  # no PREVIEW_IMAGE: dropped
    assert f"curl -fsSL {SITE_URL}/install.sh | bash" in (site / "install.html").read_text()
    build_site(tmp_path / "s", SITE_URL="https://example.test/", PREVIEW_IMAGE="https://example.test/card.png")
    for name in PAGES:
        html = (tmp_path / "s" / name).read_text()
        assert '<meta property="og:image" content="https://example.test/card.png">' in html, name
        assert '<meta name="twitter:card" content="summary_large_image">' in html, name
        assert SITE_URL not in html, name
    assert "curl -fsSL https://example.test/install.sh | bash" in (tmp_path / "s" / "install.html").read_text()
    assert 'ACCEPT_SITE_URL:-https://example.test}' in (tmp_path / "s" / "install.sh").read_text()
    for name in [*PAGES, "install.sh", "marketplace.json", "styles.css", "site.js"]:
        assert not re.search(r"__[A-Z_]+__", (tmp_path / "s" / name).read_text()), name


def test_build_fails_on_a_leftover_placeholder(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", "dist", "__pycache__", ".pytest_cache", ".accept"))
    (src / "site" / "faq.html").write_text((src / "site" / "faq.html").read_text() + "__NOT_A_THING__\n")
    env = {k: v for k, v in os.environ.items() if k not in ("SITE_URL", "PREVIEW_IMAGE")}
    p = subprocess.run(["sh", str(src / "scripts" / "build-site.sh"), "--out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, timeout=120)
    assert p.returncode != 0 and "__NOT_A_THING__" in p.stdout + p.stderr


ALLOWED_URLS = (SITE_URL + "/", "https://code.claude.com/docs/", "http://www.w3.org/2000/svg",
                "https://github.com/ashishnag124/acceptance-optimizer")  # the source repository, linked on purpose


def hrefs(html):
    return re.findall(r'(?:href|src)="([^"]*)"', html)


def test_html_is_self_contained(site):
    for name in [*PAGES, "styles.css", "site.js"]:
        text = (site / name).read_text()
        for url in re.findall(r"""(?<![\w:])(?:https?:)?//[^\s"'<>)`]+""", text):  # not vscode:// links
            assert url == SITE_URL or url.startswith(ALLOWED_URLS), f"{name}: external URL {url}"
        assert "@import" not in text and "fonts.googleapis" not in text
        for src in re.findall(r'<script[^>]*src="([^"]+)"', text):
            assert src in ("site.js", "/site.js"), f"{name}: script {src}"


def test_every_page_has_meta_nav_and_footer(site):
    for name in PAGES:
        html = (site / name).read_text()
        for needle in ("<title>", 'name="description"', 'property="og:title"', 'property="og:description"',
                       'name="theme-color"', 'rel="icon" href="data:image/svg+xml', 'name="viewport"', 'lang="en"',
                       'class="site-nav"', 'class="site-footer"', 'id="main"'):
            assert needle in html, f"{name}: {needle}"
        assert html.count("<main") == 1, name
        title = re.search(r"<title>([^<]+)</title>", html).group(1)
        assert len(title) > 10 and "__" not in title, name
        if name != "404.html":
            assert html.count('aria-current="page"') == 1, name
    titles = [re.search(r"<title>([^<]+)</title>", (site / n).read_text()).group(1) for n in PAGES]
    assert len(set(titles)) == len(titles)


PALETTE = ("--bg", "--surface", "--text", "--muted", "--border", "--accent", "--accent-on", "--code")


def test_css_defines_the_palette_for_both_modes(site):
    css = (site / "styles.css").read_text()
    light = re.search(r":root\s*\{(.*?)\}", css, re.S).group(1)
    dark = re.search(r"@media \(prefers-color-scheme: dark\)\s*\{\s*:root\s*\{(.*?)\}", css, re.S).group(1)
    for block in (light, dark):
        for var in PALETTE:
            assert re.search(re.escape(var) + r":\s*#[0-9A-Fa-f]{6};", block), var
    # "Engineering paper": warm paper and vermilion, light and dark.
    assert "--bg: #F6F2E9" in light and "--accent: #B83A0B" in light
    assert "--bg: #16140F" in dark and "--accent: #FF8F57" in dark
    assert "font-family" in css and "url(" not in css  # system fonts only, no external assets


def test_every_page_has_the_narrowing_mark_and_favicon(site):
    for name in PAGES:
        html = (site / name).read_text()
        header = re.search(r'<header class="site-header">.*?</header>', html, re.S).group(0)
        assert '<svg class="mark"' in header and 'class="acc"' in header, name
        assert 'M5 20.5h54L38.5 39v5.5h-13V39z' in header, name
        icon = re.search(r'<link rel="icon" href="([^"]+)"', html).group(1)
        assert icon.startswith("data:image/svg+xml,") and "M5%2020.5h54L38.5%2039v5.5h-13V39z" in icon, name
        assert "prefers-color-scheme:dark" in icon, name
        assert html.count('name="theme-color"') == 2, name
        # The old green check-mark icon is gone everywhere.
        for old in ("M8 16.5l5 5 11-12", "#0a6b4b", "%230a6b4b"):
            assert old not in html, f"{name}: {old}"
    assert 'class="mark mark-large"' in (site / "404.html").read_text()


def test_internal_links_are_relative_and_resolve(site):
    import html as htmllib
    from urllib.parse import urlsplit
    for name in PAGES:
        html = (site / name).read_text()
        ids = set(re.findall(r'id="([^"]+)"', html))
        for raw in hrefs(html):
            link = htmllib.unescape(raw)
            parts = urlsplit(link)
            if parts.scheme in ("http", "https", "data", "vscode", "mailto"):
                continue
            assert not parts.scheme and not parts.netloc, f"{name}: {link}"
            if name == "404.html":  # served at any missing path, so it links from the root
                assert link.startswith("/") or link.startswith("#"), f"{name}: {link}"
            else:
                assert not link.startswith("/"), f"{name}: {link} must be relative"
            path = parts.path.lstrip("/") or ("index.html" if link.startswith("/") else name)
            assert (site / path).is_file(), f"{name}: {link} does not resolve"
            if parts.fragment:
                target = ids if path == name else set(re.findall(r'id="([^"]+)"', (site / path).read_text()))
                assert parts.fragment in target, f"{name}: {link} has no such anchor"


def test_hero_install_command_comes_first(site):
    html = (site / "index.html").read_text()
    hero = "claude plugin install acceptance-optimizer --marketplace ashishnag124/acceptance-optimizer"
    first = html.index(hero)
    for other in ("/plugin install", "claude plugin marketplace add", "curl -fsSL", "install.sh",
                  "--marketplace " + SITE_URL, "extraKnownMarketplaces"):
        if other in html:
            assert first < html.index(other), other
    assert 'id="hero-install"' in html and 'class="copy"' in html[first:first + 400]
    assert "/acceptance-optimizer:accept-setup" in html
    # The proof strip states the origin-story numbers, and the page ends with the same install command.
    text = re.sub(r"<[^>]+>", "", html)  # the strip marks the old values up, so compare the text
    for stat in ("47 min &rarr; 3 min", "$6.50 &rarr; $0", "before every promotion"):
        assert stat in text, stat
    assert html.count(hero) == 2 and html.rindex(hero) > html.index('id="docs"')
    for page in ("install.html", "how-it-works.html", "setup.html", "reference.html", "faq.html"):
        assert f'href="{page}"' in html, page


def test_no_preview_or_demo_wording(site):
    """The site states what is true without preview or demo framing."""
    banned = ("early preview", "simulated", "demo project", "not measurements")
    for name in PAGES:
        text = (site / name).read_text().lower()
        for phrase in banned:
            assert phrase not in text, f"{name}: {phrase!r}"
    footer = re.search(r'<footer class="site-footer">.*?</footer>', (site / "index.html").read_text(), re.S).group(0)
    assert "preview" not in footer.lower() and "MIT licence" in footer


def test_install_page_covers_every_surface(site):
    html = (site / "install.html").read_text()
    for anchor in ("terminal", "session", "desktop", "ide", "vscode", "jetbrains", "team", "without", "oneline",
                   "manual", "agents", "not-supported", "update", "uninstall", "requirements", "downloads"):
        assert f'id="{anchor}"' in html, anchor
    for cmd in ("claude plugin install acceptance-optimizer --marketplace ashishnag124/acceptance-optimizer",
                "/plugin install acceptance-optimizer --marketplace ashishnag124/acceptance-optimizer",
                "claude plugin marketplace add ashishnag124/acceptance-optimizer",
                "claude plugin install acceptance-optimizer@acceptance-optimizer",
                f"claude plugin install acceptance-optimizer --marketplace {SITE_URL}/marketplace.json",
                f"curl -fsSL {SITE_URL}/install.sh | bash", "claude plugin update acceptance-optimizer@acceptance-optimizer",
                "claude plugin uninstall acceptance-optimizer@acceptance-optimizer", "--scope project",
                "vscode://anthropic.claude-code/install-plugin?plugin=acceptance-optimizer&amp;marketplace=ashishnag124/acceptance-optimizer"):
        assert cmd in html, cmd
    team = re.search(r'id="team".*?<pre><code>(\{.*?\})</code></pre>', html, re.S).group(1)
    settings = json.loads(team)
    assert settings["enabledPlugins"] == {"acceptance-optimizer@acceptance-optimizer": True}
    assert settings["extraKnownMarketplaces"]["acceptance-optimizer"]["source"] == \
        {"source": "github", "repo": "ashishnag124/acceptance-optimizer"}


def _help(cmd):
    if cmd == "bootstrap":
        argv = [BASH or "bash", str(ROOT / "scripts" / "bootstrap.sh"), "--help"]
    elif cmd == "install.sh":
        argv = [SH, str(ROOT / "install.sh"), "--help"]
    else:
        argv = [sys.executable, str(ROOT / "bin" / "accept"), cmd, "--help"]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    return p.stdout + p.stderr


def test_documented_flags_exist(site):
    """Every option the site shows for a command exists in that command's --help."""
    import html as htmllib
    pages = {n: (site / n).read_text() for n in PAGES}
    sections = []
    for name, html in pages.items():
        for m in re.finditer(r'<(section|dl)[^>]*data-cmd="([^"]+)"[^>]*>(.*?)</\1>', html, re.S):
            sections.append((name, m.group(2), htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(3)))))
    cmds = {c for _, c, _ in sections}
    assert {"scan", "plan", "select", "run", "status", "register", "learn", "tune", "gate", "wire", "audit", "check",
            "eval", "bootstrap", "install.sh"} <= cmds
    for name, cmd, text in sections:
        helptext = _help(cmd)
        for flag in set(re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", text)):
            assert flag in helptext, f"{name}: {cmd} {flag} is not in its --help"
    # and the other way round: every accept option is on reference.html
    ref = {c: t for n, c, t in sections if n == "reference.html"}
    for cmd in ("plan", "select", "run", "status", "register", "learn", "tune", "gate", "wire", "eval"):
        opts = set(re.findall(r"(?<![\w-])(--[a-z][a-z-]+)", _help(cmd))) - {"--help"}
        missing = sorted(o for o in opts if o not in ref.get(cmd, ""))
        assert not missing, f"reference.html: accept {cmd} options missing: {missing}"
    # Commands shown anywhere on the site as `accept <sub> --flag` use real flags too.
    for name, html in pages.items():
        for sub, flags in re.findall(r"<code>accept ([a-z]+)((?: --[a-z-]+)+)", html):
            helptext = _help(sub)
            for flag in flags.split():
                assert flag in helptext, f"{name}: accept {sub} {flag}"


def test_marked_upcoming_features(site):
    """Sentences about 0.3.1 features carry the marker until the feature is in the tree."""
    text = " ".join((site / n).read_text() for n in PAGES)
    have_eval_notice = "eval_notice" in (ROOT / "bin" / "accept").read_text() + \
        "".join(p.read_text() for p in (ROOT / "hooks").glob("*.py"))
    assert ("eval_notice" in text) and (have_eval_notice or "(coming in 0.3.1)" in text)
    if "--decline" in text:
        assert "--decline" in _help("wire")


def test_bootstrap_syntax():
    if BASH:
        assert subprocess.run([BASH, "-n", str(ROOT / "scripts" / "bootstrap.sh")]).returncode == 0
    assert subprocess.run([SH, "-n", str(ROOT / "scripts" / "build-site.sh")]).returncode == 0
    text = (ROOT / "scripts" / "bootstrap.sh").read_text()
    assert "set -euo pipefail" in text
    assert text.rstrip().splitlines()[-1] == 'main "$@"'  # a truncated download defines functions only


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_shellcheck():
    for f in ("scripts/bootstrap.sh", "scripts/build-site.sh", "install.sh"):
        p = subprocess.run(["shellcheck", "-S", "warning", str(ROOT / f)], capture_output=True, text=True)
        assert p.returncode == 0, p.stdout


@pytest.fixture(scope="module")
def server(site):
    """Serve the built site over local HTTP on a random port."""
    import functools
    import http.server
    import threading

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def boot(home, site_url, *args, stdin_script=None, path=None):
    """Run the served install.sh the way users do: curl ... | bash -s -- ARGS."""
    env = dict(os.environ, HOME=str(home), ACCEPT_SITE_URL=site_url, PATH=path or os.environ["PATH"])
    env.pop("ACCEPT_HOME", None)
    env["CLAUDE_CONFIG_DIR"] = str(home / ".claude-config")  # never touch the real user config
    if stdin_script is None:
        cmd = f'curl -fsSL "{site_url}/install.sh" | bash -s -- ' + " ".join(args)
        p = subprocess.run([BASH, "-c", cmd], capture_output=True, text=True, env=env, timeout=180)
    else:
        p = subprocess.run([BASH, "-s", "--", *args], input=stdin_script, capture_output=True, text=True,
                           env=env, timeout=180)
    return p.returncode, p.stdout + p.stderr


@needs_bash_curl
def test_bootstrap_installs_upgrades_and_uninstalls(server, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "mine").write_text("keep me\n")
    code, out = boot(home, server, "--no-claude")
    assert code == 0, out
    root = home / ".acceptance-optimizer"
    version = (ROOT / ".claude-plugin" / "plugin.json").read_text()
    version = json.loads(version)["version"]
    assert os.readlink(root / "current") == version
    assert "Checksum OK" in out and "is not on your PATH" in out
    assert "/acceptance-optimizer:accept-setup" in out and "accept scan && accept plan" in out
    assert "claude plugin" not in out  # --no-claude: Claude Code untouched
    accept = home / ".local" / "bin" / "accept"
    assert os.readlink(accept) == str(root / "current" / "bin" / "accept")
    p = subprocess.run([str(accept), "--help"], capture_output=True, text=True)
    assert p.returncode == 0 and "scan" in p.stdout
    p = subprocess.run(["accept-eval", "--help"], capture_output=True, text=True,
                       env=dict(os.environ, PATH=f"{home}/.local/bin:{os.environ['PATH']}"))
    assert p.returncode == 0
    # Upgrade to the same version is idempotent.
    before = sorted(str(p.relative_to(home)) for p in home.rglob("*"))
    code, out2 = boot(home, server, "--no-claude")
    assert code == 0, out2
    assert sorted(str(p.relative_to(home)) for p in home.rglob("*")) == before
    assert subprocess.run([str(accept), "--help"], capture_output=True).returncode == 0
    code, out3 = boot(home, server, "--version")
    assert code == 0 and f"installed: {version}" in out3
    # Uninstall removes the install root and our links only.
    code, out4 = boot(home, server, "--uninstall", "--no-claude")
    assert code == 0, out4
    assert not root.exists() and not os.path.lexists(accept)
    assert (home / ".local" / "bin" / "mine").read_text() == "keep me\n"


@needs_bash_curl
def test_bootstrap_upgrades_to_a_new_version(tmp_path):
    # Build a second release (current version -> 9.9.9) from a copy of the tree, outside git.
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", "dist", "__pycache__", ".pytest_cache", ".accept"))
    home = tmp_path / "home"
    home.mkdir()
    build_site(tmp_path / "v1", root=src)
    code, out = boot(home, (tmp_path / "v1").as_uri(), "--no-claude", "--dir", str(tmp_path / "inst"))
    assert code == 0, out
    pj = src / ".claude-plugin" / "plugin.json"
    old = json.loads(pj.read_text())["version"]
    pj.write_text(pj.read_text().replace(f'"version": "{old}"', '"version": "9.9.9"'))
    (src / "bin" / "accept-extra").write_text("#!/bin/sh\necho extra\n")
    (src / "bin" / "accept-extra").chmod(0o755)
    build_site(tmp_path / "v2", root=src)
    code, out = boot(home, (tmp_path / "v2").as_uri(), "--no-claude", "--dir", str(tmp_path / "inst"))
    assert code == 0, out
    assert f"Upgraded {old} -> 9.9.9" in out
    assert os.readlink(tmp_path / "inst" / "current") == "9.9.9"
    assert sorted(p.name for p in (tmp_path / "inst").iterdir() if not p.name.startswith(".")) == \
        sorted([old, "9.9.9", "current"])  # the previous version is kept for a rollback
    assert subprocess.run([str(home / ".local" / "bin" / "accept-extra")], capture_output=True,
                          text=True).stdout == "extra\n"


@needs_bash_curl
def test_bootstrap_rejects_a_bad_checksum(site, tmp_path):
    bad = tmp_path / "bad"
    shutil.copytree(site, bad)
    (bad / "acceptance-optimizer.tgz.sha256").write_text("0" * 64 + "  acceptance-optimizer.tgz\n")
    home = tmp_path / "home"
    home.mkdir()
    code, out = boot(home, bad.as_uri(), "--no-claude")
    assert code != 0 and "checksum mismatch" in out
    assert not (home / ".acceptance-optimizer").exists() and not (home / ".local").exists()


@needs_bash_curl
def test_bootstrap_truncated_download_runs_nothing(site, tmp_path):
    text = (site / "install.sh").read_text()
    home = tmp_path / "home"
    home.mkdir()
    for cut in (len(text) // 3, len(text) // 2, len(text) - 12):
        boot(home, site.as_uri(), "--no-claude", stdin_script=text[:cut])
        assert list(home.iterdir()) == [], cut


@needs_bash_curl
def test_bootstrap_refuses_a_foreign_dir_and_old_python(server, tmp_path):
    home = tmp_path / "home"
    (home / "stuff").mkdir(parents=True)
    (home / "stuff" / "notes.txt").write_text("x")
    code, out = boot(home, server, "--no-claude", "--dir", str(home / "stuff"))
    assert code != 0 and "not an acceptance-optimizer install root" in out
    code, out = boot(home, server, "--uninstall", "--no-claude", "--dir", str(home / "stuff"))
    assert code == 0 and (home / "stuff" / "notes.txt").exists()
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "python3").write_text("#!/bin/sh\necho 3.8.10\nexit 1\n")
    (fake / "python3").chmod(0o755)
    code, out = boot(home, server, "--no-claude", path=f"{fake}:{os.environ['PATH']}")
    assert code != 0 and "3.9 or newer" in out


@needs_bash_curl
@pytest.mark.skipif(not shutil.which("claude"), reason="claude CLI not installed")
def test_bootstrap_registers_the_claude_plugin(server, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), CLAUDE_CONFIG_DIR=str(home / ".claude-config"))
    code, out = boot(home, server)
    assert code == 0, out
    assert "Registered the Claude Code plugin acceptance-optimizer@acceptance-optimizer" in out, out
    p = subprocess.run(["claude", "plugin", "list"], capture_output=True, text=True, env=env, timeout=120)
    assert "acceptance-optimizer@acceptance-optimizer" in p.stdout
    assert str(home / ".acceptance-optimizer" / "current") in p.stdout  # loads in place from current
    code, out = boot(home, server, "--uninstall")
    assert code == 0 and "Uninstalled the Claude Code plugin" in out and "Removed the acceptance-optimizer marketplace" in out
    p = subprocess.run(["claude", "plugin", "list"], capture_output=True, text=True, env=env, timeout=120)
    assert "acceptance-optimizer@acceptance-optimizer" not in p.stdout


SPACING_SCALE = {"--s-1": ".25rem", "--s-2": ".5rem", "--s-3": ".75rem", "--s-4": "1rem", "--s-5": "1.5rem",
                 "--s-6": "2rem", "--s-7": "3rem", "--s-8": "4rem", "--s-9": "6rem"}


def test_css_spacing_comes_from_the_scale(site):
    """Every margin, padding and gap uses the spacing scale (custom properties defined once in :root),
    so the site keeps one rhythm. Allowed besides var(...): 0, 1px/2px hairline offsets in calc(),
    and em values, which are typographic (inline code padding) rather than layout."""
    css = (site / "styles.css").read_text()
    root = re.search(r":root\s*\{(.*?)\}", css, re.S).group(1)
    for var, value in SPACING_SCALE.items():
        assert re.search(re.escape(var) + r":\s*" + re.escape(value) + ";", root), var
    body = css.replace(root, "")
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    bad = []
    for prop, value in re.findall(r"(?<![\w-])((?:margin|padding|gap|row-gap|column-gap)(?:-[a-z]+)?)\s*:\s*([^;}]+)", body):
        literals = re.findall(r"(?<![\w.-])-?\d*\.?\d+(?:px|rem)\b", value)
        if any(float(re.sub(r"[a-z]+$", "", v)) != 0 for v in literals) and "calc(" not in value:
            bad.append(f"{prop}: {value.strip()}")
    assert not bad, "off-scale spacing literals: " + "; ".join(bad)
