#!/usr/bin/env bash
# acceptance-optimizer machine bootstrap, served as <site>/install.sh:
#
#   curl -fsSL __SITE_URL__/install.sh | bash
#   curl -fsSL __SITE_URL__/install.sh | bash -s -- [options]
#
#   --no-claude      do not register the Claude Code plugin
#   --dir DIR        install root (default ~/.acceptance-optimizer, or $ACCEPT_HOME)
#   --bin-dir DIR    where the `accept` links go (default ~/.local/bin)
#   --uninstall      remove the plugin registration, the links and the install root
#   --version        print the version this installer installs and the installed one
#   -h, --help       this text
#
# Downloads acceptance-optimizer.tgz, checks its sha256, unpacks it to DIR/<version>,
# points DIR/current at it and links `accept` into the bin dir. No sudo. Needs curl,
# tar and python3 >= 3.9. Running it again upgrades in place.
#
# This is not the per-project installer. That one is install.sh inside the package
# (DIR/current/install.sh); it copies `accept` into a repository and can add the
# pre-push hook, the CI workflow, the skill and the AGENTS.md section.
#
# The whole script is one function called on the last line, so a truncated download
# runs nothing.
set -euo pipefail

main() {
  local site="${ACCEPT_SITE_URL:-__SITE_URL__}"
  local built_version="__VERSION__"
  local name="acceptance-optimizer"
  local root="${ACCEPT_HOME:-$HOME/.acceptance-optimizer}"
  local bin_dir="$HOME/.local/bin"
  local use_claude=1 action=install

  while [ $# -gt 0 ]; do
    case "$1" in
      --no-claude) use_claude=0 ;;
      --dir) [ $# -ge 2 ] || die "--dir needs a directory"; root=$2; shift ;;
      --dir=*) root=${1#--dir=} ;;
      --bin-dir) [ $# -ge 2 ] || die "--bin-dir needs a directory"; bin_dir=$2; shift ;;
      --bin-dir=*) bin_dir=${1#--bin-dir=} ;;
      --uninstall) action=uninstall ;;
      --version) action=version ;;
      -h|--help) action=help ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
  done
  site=${site%/}
  case "$root" in /*) ;; *) root="$PWD/$root" ;; esac
  case "$bin_dir" in /*) ;; *) bin_dir="$PWD/$bin_dir" ;; esac

  case "$action" in
    help)
      cat <<EOF
acceptance-optimizer installer ($built_version)
  curl -fsSL $site/install.sh | bash -s -- [options]
  --no-claude    do not register the Claude Code plugin
  --dir DIR      install root (default ~/.acceptance-optimizer)
  --bin-dir DIR  where the accept links go (default ~/.local/bin)
  --uninstall    remove the plugin registration, the links and the install root
  --version      print the version this installer installs and the installed one
EOF
      return 0 ;;
    version)
      echo "installer: $built_version"
      if [ -L "$root/current" ]; then echo "installed: $(readlink "$root/current") in $root"
      else echo "installed: none in $root"; fi
      return 0 ;;
    uninstall) uninstall; return 0 ;;
  esac
  install
}

say() { printf '%s\n' "$*"; }
die() { printf 'acceptance-optimizer install: %s\n' "$*" >&2; exit 1; }

need_tools() {
  local t
  for t in curl tar; do
    command -v "$t" >/dev/null 2>&1 || die "$t is required and was not found"
  done
  command -v python3 >/dev/null 2>&1 ||
    die "python3 (3.9 or newer) is required and was not found. Install Python 3.9+ and run this again."
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' ||
    die "python3 is $(python3 -c 'import platform; print(platform.python_version())'); acceptance-optimizer needs 3.9 or newer."
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
  else python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
  fi
}

fetch() { curl -fsSL --retry 2 -o "$2" "$1" || die "download failed: $1"; }

install() {
  need_tools
  local tmp
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/acceptance-optimizer.XXXXXX")
  # shellcheck disable=SC2064
  trap "rm -rf '$tmp'" EXIT

  say "Downloading $site/$name.tgz"
  fetch "$site/$name.tgz" "$tmp/$name.tgz"
  fetch "$site/$name.tgz.sha256" "$tmp/$name.tgz.sha256"
  local want got
  want=$(cut -d' ' -f1 < "$tmp/$name.tgz.sha256" | tr 'A-F' 'a-f')
  got=$(sha256_of "$tmp/$name.tgz")
  [ "${#want}" -eq 64 ] || die "the checksum file is not a sha256 digest"
  [ "$want" = "$got" ] || die "checksum mismatch: expected $want, got $got. Nothing was installed."
  say "Checksum OK ($got)"

  mkdir -p "$tmp/x"
  tar -xzf "$tmp/$name.tgz" -C "$tmp/x"
  local pkg="$tmp/x/$name"
  [ -f "$pkg/bin/accept" ] && [ -f "$pkg/.claude-plugin/plugin.json" ] ||
    die "the archive does not contain $name/bin/accept and $name/.claude-plugin/plugin.json"
  local version
  version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$pkg/.claude-plugin/plugin.json")
  case "$version" in ''|*/*|.*) die "bad version in plugin.json: $version" ;; esac

  mkdir -p "$root"
  [ -e "$root/.$name-root" ] || [ -z "$(ls -A "$root")" ] ||
    die "$root exists and is not an acceptance-optimizer install root; choose another with --dir"
  : > "$root/.$name-root"
  local previous=""
  [ -L "$root/current" ] && previous=$(readlink "$root/current")

  # Unpack beside the target, then swap it in, so an interrupted run leaves the old copy.
  rm -rf "$root/.incoming"
  mv "$pkg" "$root/.incoming"
  chmod 755 "$root/.incoming/bin/"* 2>/dev/null || true
  rm -rf "$root/$version"
  mv "$root/.incoming" "$root/$version"
  ln -sfn "$version" "$root/current"
  # Keep the version just replaced (for a manual rollback) and drop older ones.
  local d
  for d in "$root"/*; do
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    case "${d##*/}" in "$version"|"$previous") ;; *) rm -rf "$d" ;; esac
  done
  if [ -n "$previous" ] && [ "$previous" != "$version" ]; then
    say "Upgraded $previous -> $version in $root"
  else
    say "Installed $version in $root"
  fi

  link_bins
  if [ "$use_claude" -eq 1 ]; then register_plugin; fi

  say ""
  say "Next steps:"
  say "  1. Open Claude Code in a project and run /$name:accept-setup"
  say "  2. Without Claude Code: cd your-project && accept scan && accept plan"
  say "  3. Per-project hook, CI workflow, AGENTS.md: sh $root/current/install.sh --help"
  say "  4. Docs: $root/current/README.md  Remove: curl -fsSL $site/install.sh | bash -s -- --uninstall"
}

link_bins() {
  mkdir -p "$bin_dir"
  local f n target
  for f in "$root/current/bin/"accept*; do
    [ -f "$f" ] || continue
    n=${f##*/}
    target="$root/current/bin/$n"
    if [ -e "$bin_dir/$n" ] && [ ! -L "$bin_dir/$n" ]; then
      say "Skipped $bin_dir/$n: a file that is not a link is already there"
      continue
    fi
    if [ -L "$bin_dir/$n" ]; then
      case "$(readlink "$bin_dir/$n")" in
        "$root"/*) ;;
        *) say "Skipped $bin_dir/$n: it links somewhere else ($(readlink "$bin_dir/$n"))"; continue ;;
      esac
    fi
    ln -sfn "$target" "$bin_dir/$n"
  done
  # Drop links to commands that the new version no longer has.
  for f in "$bin_dir/"accept*; do
    [ -L "$f" ] || continue
    case "$(readlink "$f")" in "$root"/*) [ -e "$f" ] || rm -f "$f" ;; esac
  done
  say "Linked accept into $bin_dir"
  case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) say "Note: $bin_dir is not on your PATH. Add this to your shell profile:"
       say "  export PATH=\"$bin_dir:\$PATH\"" ;;
  esac
}

register_plugin() {
  local mk="$root/current"
  local add="claude plugin marketplace add \"$mk\""
  local inst="claude plugin install $name@$name"
  if ! command -v claude >/dev/null 2>&1; then
    say "Claude Code (claude) not found. To add the plugin later, run:"
    say "  $add && $inst"
    return 0
  fi
  # </dev/null: under `curl | bash` stdin is this script.
  if claude plugin marketplace add "$mk" </dev/null >/dev/null 2>&1 &&
     claude plugin install "$name@$name" </dev/null >/dev/null 2>&1; then
    # A re-run after an upgrade: record the new version (the files load in place).
    claude plugin update "$name@$name" </dev/null >/dev/null 2>&1 || true
    say "Registered the Claude Code plugin $name@$name (local marketplace at $mk)"
  else
    say "Could not register the Claude Code plugin automatically. Run:"
    say "  $add"
    say "  $inst"
  fi
}

uninstall() {
  if [ "$use_claude" -eq 1 ] && command -v claude >/dev/null 2>&1; then
    claude plugin uninstall "$name@$name" </dev/null >/dev/null 2>&1 &&
      say "Uninstalled the Claude Code plugin $name@$name" || true
    # Remove the marketplace only if it is the one this installer registered.
    if claude plugin marketplace list </dev/null 2>/dev/null | grep -F "$root/current" >/dev/null; then
      claude plugin marketplace remove "$name" </dev/null >/dev/null 2>&1 &&
        say "Removed the $name marketplace" || true
    fi
  fi
  local f
  for f in "$bin_dir/"accept*; do
    [ -L "$f" ] || continue
    case "$(readlink "$f")" in "$root"/*) rm -f "$f"; say "Removed $f" ;; esac
  done
  if [ -e "$root/.$name-root" ]; then
    rm -rf "$root"
    say "Removed $root"
  elif [ -e "$root" ]; then
    say "Left $root in place: it is not an acceptance-optimizer install root"
  else
    say "Nothing installed in $root"
  fi
  say "Projects you set up keep their accept.json and .accept/; delete those by hand if you want."
}

main "$@"
