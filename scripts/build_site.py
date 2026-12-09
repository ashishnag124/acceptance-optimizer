#!/usr/bin/env python3
"""Build the static distribution site (see scripts/build-site.sh for usage).

Output (default dist/site/):
  *.html, styles.css, site.js      pages from site/, placeholders filled in; every page gets the
                                   shared <head> tags (__HEAD__), header and nav (__HEADER__)
                                   and footer (__FOOTER__)
  install.sh                       the bootstrap (scripts/bootstrap.sh)
  acceptance-optimizer.tgz         the plugin tree under one top-level dir
  acceptance-optimizer.tgz.sha256
  acceptance-optimizer.zip         the same tree, for Claude Code's `archive` plugin source
  acceptance-optimizer.zip.sha256
  marketplace.json                 a URL-hosted marketplace whose plugin is the zip
  VERSION

The package holds every git-tracked or untracked, non-ignored file (or, outside a git
work tree, every file) except .git, dist/, site/, .accept/ and caches. Output is
byte-for-byte reproducible for the same tree, SITE_URL and PREVIEW_IMAGE: entries are
sorted, owners and timestamps fixed (SOURCE_DATE_EPOCH, else the last commit time).
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "acceptance-optimizer"
DEFAULT_SITE_URL = "https://acceptance-optimizer.launchpa.dev"
EXCLUDE_TOP = {".git", "dist", "site", ".accept", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "node_modules"}
EXCLUDE_ANY = {"__pycache__", ".DS_Store"}
EXCLUDE_FILES = {".claude/settings.local.json"}
TEXT_SUFFIXES = {".html", ".css", ".js", ".txt", ".xml", ".json", ".webmanifest", ".svg"}
REPO_URL = "https://github.com/ashishnag124/acceptance-optimizer"
# The site's navigation, in order: (file, label). Every page in it must exist in site/.
NAV = [("index.html", "Home"), ("install.html", "Install"), ("how-it-works.html", "How it works"),
       ("setup.html", "Setup"), ("reference.html", "Reference"), ("faq.html", "FAQ")]
# Brand: icon 1 "Narrowing" (many tests in, one out) in the "Engineering paper" palette.
# The page colours live in site/styles.css as custom properties; these are the same values
# for the places CSS cannot reach (browser chrome and the favicon).
THEME_LIGHT = "#F6F2E9"  # paper
THEME_DARK = "#16140F"   # paper, dark
MARK_SHAPES = ('<rect class="ink" fill="currentColor" x="5" y="4" width="15" height="11" rx="2.5"/>'
               '<rect class="ink" fill="currentColor" x="24.5" y="4" width="15" height="11" rx="2.5"/>'
               '<rect class="ink" fill="currentColor" x="44" y="4" width="15" height="11" rx="2.5"/>'
               '<path class="ink" fill="currentColor" d="M5 20.5h54L38.5 39v5.5h-13V39z"/>'
               '<circle class="acc" fill="#B83A0B" cx="32" cy="55" r="7"/>')


def mark(size, cls="mark"):
    """The Narrowing mark as inline SVG; .ink and .acc take their colours from the CSS variables."""
    return (f'<svg class="{cls}" width="{size}" height="{size}" viewBox="0 0 64 64" aria-hidden="true" '
            f'focusable="false">{MARK_SHAPES}</svg>')


LOGO = mark(30)
# The favicon follows the browser's colour scheme: ink and vermilion on light tabs, paper and
# light vermilion on dark ones.
_FAVICON_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><style>"
                ".i{fill:#1B1913}.a{fill:#B83A0B}"
                "@media (prefers-color-scheme:dark){.i{fill:#EEE7D7}.a{fill:#FF8F57}}</style>"
                + MARK_SHAPES.replace('class="ink" fill="currentColor"', "class='i'")
                .replace('class="acc" fill="#B83A0B"', "class='a'").replace('"', "'") + "</svg>")
FAVICON = "data:image/svg+xml," + _FAVICON_SVG.replace("%", "%25").replace("#", "%23").replace("<", "%3C").replace(">", "%3E").replace(" ", "%20")


def package_files(root):
    """Relative paths (posix strings) of the files that go into the package, sorted."""
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             capture_output=True, check=True).stdout
        names = [n for n in out.decode().split("\0") if n]
    except (OSError, subprocess.CalledProcessError):
        names = [str(p.relative_to(root).as_posix()) for p in root.rglob("*") if p.is_file() or p.is_symlink()]
    keep = []
    for n in sorted(set(names)):
        parts = n.split("/")
        if parts[0] in EXCLUDE_TOP or EXCLUDE_ANY.intersection(parts) or n in EXCLUDE_FILES or n.endswith(".pyc"):
            continue
        p = root / n
        if p.is_symlink() or not p.is_file():  # deleted but still tracked, or a link: skip
            continue
        keep.append(n)
    return keep


def source_epoch(root):
    if os.environ.get("SOURCE_DATE_EPOCH", "").isdigit():
        return int(os.environ["SOURCE_DATE_EPOCH"])
    try:
        return int(subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%ct"],
                                  capture_output=True, check=True, text=True).stdout.strip() or 0)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return 0


def mode_of(path):
    return 0o755 if os.access(path, os.X_OK) else 0o644


def dirs_of(files):
    out = set()
    for f in files:
        parts = f.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            out.add("/".join(parts[:i]))
    return sorted(out)


def build_tgz(root, files, epoch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        def info(arc, mode, size=0, kind=tarfile.REGTYPE):
            ti = tarfile.TarInfo(arc)
            ti.mode, ti.size, ti.type, ti.mtime = mode, size, kind, epoch
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            return ti
        tar.addfile(info(NAME, 0o755, kind=tarfile.DIRTYPE))
        entries = [(d, None) for d in dirs_of(files)] + [(f, f) for f in files]
        for arc, f in sorted(entries):
            if f is None:
                tar.addfile(info(f"{NAME}/{arc}", 0o755, kind=tarfile.DIRTYPE))
            else:
                data = (root / f).read_bytes()
                tar.addfile(info(f"{NAME}/{arc}", mode_of(root / f), len(data)), io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0, compresslevel=9) as gz:
        gz.write(buf.getvalue())
    return out.getvalue()


def build_zip(root, files, epoch):
    dt = time.gmtime(max(epoch, 315532800))[:6]  # zip cannot store dates before 1980
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        entries = [(d + "/", None) for d in dirs_of(files)] + [(f, f) for f in files]
        root_info = zipfile.ZipInfo(NAME + "/", dt)
        root_info.external_attr = (0o40755 << 16) | 0x10
        z.writestr(root_info, b"")
        for arc, f in sorted(entries):
            zi = zipfile.ZipInfo(f"{NAME}/{arc}", dt)
            zi.create_system = 3  # unix, so the mode bits are honoured
            if f is None:
                zi.external_attr = (0o40755 << 16) | 0x10
                z.writestr(zi, b"")
            else:
                zi.external_attr = ((0o100000 | mode_of(root / f)) << 16)
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, (root / f).read_bytes())
    return out.getvalue()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def human(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def page_parts(name, preview):
    """The shared head tags, header and footer for one page. Links are relative to the site root;
    404.html is served at any missing path, so its links and assets start with "/" instead."""
    pre = "/" if name == "404.html" else ""
    head = [
        '<meta property="og:type" content="website">',
        f'<meta name="theme-color" media="(prefers-color-scheme: light)" content="{THEME_LIGHT}">',
        f'<meta name="theme-color" media="(prefers-color-scheme: dark)" content="{THEME_DARK}">',
        f'<link rel="icon" href="{FAVICON}">',
        f'<link rel="stylesheet" href="{pre}styles.css">',
        f'<script src="{pre}site.js" defer></script>',
    ]
    if preview:
        head[3:3] = ['<meta property="og:image" content="__PREVIEW_IMAGE__">',
                     '<meta name="twitter:card" content="summary_large_image">']
    def href(page):
        if not pre:
            return page
        return "/" if page == "index.html" else "/" + page

    current = ' aria-current="page"'
    nav = "\n".join('      <li><a href="%s"%s>%s</a></li>' % (href(page), current if page == name else "", label)
                    for page, label in NAV)
    header = ('<a class="skip" href="#main">Skip to content</a>\n'
              '<header class="site-header">\n  <div class="wrap">\n'
              f'    <a class="brand" href="{href("index.html")}">{LOGO}<span>acceptance-optimizer</span></a>\n'
              '    <nav class="site-nav" aria-label="Site">\n    <ul>\n' + nav + '\n    </ul>\n    </nav>\n'
              '  </div>\n</header>')
    links = "\n".join(f'      <li><a href="{href(page)}">{label}</a></li>' for page, label in NAV)
    footer = ('<footer class="site-footer">\n  <div class="wrap">\n    <ul>\n' + links
              + f'\n      <li><a href="{REPO_URL}">Source on GitHub</a></li>\n'
              f'      <li><a href="{REPO_URL}/issues">Report a problem</a></li>\n    </ul>\n'
              '    <p>acceptance-optimizer v__VERSION__. MIT licence. An independent project, not affiliated with Anthropic.</p>\n'
              '  </div>\n</footer>')
    return {"__HEAD__": "\n".join(head), "__HEADER__": header, "__FOOTER__": footer,
            "__MARK_LARGE__": mark(96, "mark mark-large")}


def render(text, subs, preview):
    if not preview:
        # No preview image: drop the og:image tag and the large-card hint that needs it.
        text = "".join(line for line in text.splitlines(keepends=True)
                       if "__PREVIEW_IMAGE__" not in line and "summary_large_image" not in line)
    for k, v in subs.items():
        text = text.replace(k, v)
    left = sorted(set(re.findall(r"__[A-Z][A-Z0-9_]+__", text)))
    if left:
        raise SystemExit(f"build-site: unknown placeholders left: {', '.join(left)}")
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the static distribution site.")
    ap.add_argument("--out", default=str(ROOT / "dist" / "site"), help="output directory (default dist/site)")
    args = ap.parse_args(argv)

    site_url = (os.environ.get("SITE_URL") or DEFAULT_SITE_URL).rstrip("/")
    if not re.fullmatch(r"(https?|file)://[^\s\"'<>]+", site_url):
        raise SystemExit(f"build-site: SITE_URL is not a URL: {site_url!r}")
    preview = os.environ.get("PREVIEW_IMAGE", "").strip()
    if re.search(r"[\s\"'<>]", preview):
        raise SystemExit("build-site: PREVIEW_IMAGE must be a plain URL")
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    version = manifest["version"]

    files = package_files(ROOT)
    for required in ("bin/accept", ".claude-plugin/plugin.json"):
        if required not in files:
            raise SystemExit(f"build-site: {required} is missing from the package")
    epoch = source_epoch(ROOT)
    tgz = build_tgz(ROOT, files, epoch)
    zp = build_zip(ROOT, files, epoch)

    out = Path(args.out).resolve()
    if out == ROOT or ROOT.is_relative_to(out):
        raise SystemExit(f"build-site: refusing to write to {out}")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    subs = {
        "__SITE_URL__": site_url,
        "__VERSION__": version,
        "__TGZ_SHA256__": sha256(tgz),
        "__TGZ_SIZE__": human(len(tgz)),
        "__ZIP_SHA256__": sha256(zp),
        "__PREVIEW_IMAGE__": preview,
    }
    (out / f"{NAME}.tgz").write_bytes(tgz)
    (out / f"{NAME}.tgz.sha256").write_text(f"{sha256(tgz)}  {NAME}.tgz\n")
    (out / f"{NAME}.zip").write_bytes(zp)
    (out / f"{NAME}.zip.sha256").write_text(f"{sha256(zp)}  {NAME}.zip\n")
    (out / "VERSION").write_text(version + "\n")

    boot = render((ROOT / "scripts" / "bootstrap.sh").read_text(), subs, preview)
    (out / "install.sh").write_text(boot)
    (out / "install.sh").chmod(0o755)

    for page, _ in NAV:
        if not (ROOT / "site" / page).is_file():
            raise SystemExit(f"build-site: site/{page} is in the navigation but missing")
    for src in sorted((ROOT / "site").rglob("*")):
        if not src.is_file() or EXCLUDE_ANY.intersection(src.parts):
            continue
        dest = out / src.relative_to(ROOT / "site")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix == ".html":
            text = src.read_text()
            for key, value in page_parts(src.name, preview).items():
                text = text.replace(key, value)
            dest.write_text(render(text, subs, preview))
        elif src.suffix in TEXT_SUFFIXES:
            dest.write_text(render(src.read_text(), subs, preview))
        else:
            shutil.copyfile(src, dest)

    # A URL-hosted marketplace: Claude Code downloads only this file, so the plugin entry
    # must use a remote source; `archive` (a zip over HTTPS, pinned by sha256) is the one
    # that needs no git host.
    market = {
        "name": NAME,
        "description": "acceptance-optimizer, served from " + site_url,
        "owner": {"name": "acceptance-optimizer contributors", "url": site_url},
        "plugins": [{
            "name": NAME,
            "source": {"source": "archive", "url": f"{site_url}/{NAME}.zip", "sha256": sha256(zp)},
            "description": manifest["description"],
            "version": version,
            "homepage": site_url,
            "license": manifest.get("license", "MIT"),
        }],
    }
    (out / "marketplace.json").write_text(json.dumps(market, indent=2) + "\n")

    print(f"build-site: {NAME} {version}, {len(files)} files packaged, SITE_URL={site_url}")
    try:
        shown = out.relative_to(ROOT)
    except ValueError:
        shown = out
    for p in sorted(out.rglob("*")):
        if p.is_file():
            print(f"  {p.stat().st_size:>9}  {shown / p.relative_to(out)}")
    print(f"  sha256 {NAME}.tgz {sha256(tgz)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
