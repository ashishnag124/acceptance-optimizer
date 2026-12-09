#!/bin/sh
# Per-project installer: copies acceptance-optimizer into one repository, for use without
# the Claude Code plugin. (The machine-wide one-line installer served by the website is
# scripts/bootstrap.sh; after it runs, this file is ~/.acceptance-optimizer/current/install.sh.)
#
#   sh install.sh [options] [TARGET]      TARGET defaults to the current directory
#
#   --bin-dir DIR   where to copy accept, accept-eval and accept-wire, relative to TARGET (default: scripts)
#   --hook          install the git pre-push hook that runs `accept check`
#   --workflow      install .github/workflows/accept.yml
#   --skill DIR     copy the acceptance and accept-setup skills to TARGET/DIR/ (e.g. .agents/skills)
#   --agents-md     append the generic acceptance rules to TARGET/AGENTS.md (once)
#   --all           --hook --workflow --agents-md
#   --force         overwrite files that exist and differ
#
# Never overwrites a different file without --force. Running it twice changes nothing.
# Exit status: 0 when everything requested is in place, 1 if something was skipped
# because a different file exists, 2 on a usage error.
set -eu

SRC=$(cd "$(dirname "$0")" && pwd)
TARGET=.
BIN_DIR=scripts
HOOK=0 WORKFLOW=0 SKILL_DIR= AGENTS=0 FORCE=0 CONFLICT=0

usage() { sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --bin-dir) [ $# -ge 2 ] || usage; BIN_DIR=$2; shift ;;
    --hook) HOOK=1 ;;
    --workflow) WORKFLOW=1 ;;
    --skill) [ $# -ge 2 ] || usage; SKILL_DIR=$2; shift ;;
    --agents-md) AGENTS=1 ;;
    --all) HOOK=1 WORKFLOW=1 AGENTS=1 ;;
    --force) FORCE=1 ;;
    -h|--help) usage ;;
    -*) echo "install.sh: unknown option $1" >&2; usage ;;
    *) TARGET=$1 ;;
  esac
  shift
done

[ -d "$TARGET" ] || { echo "install.sh: $TARGET is not a directory" >&2; exit 2; }
TARGET=$(cd "$TARGET" && pwd)
BIN_DIR=${BIN_DIR%/}

# put SRC_FILE DEST [MODE]: copy unless DEST exists and differs (then needs --force).
put() {
  src=$1 dest=$2 mode=${3:-644}
  rel=${dest#"$TARGET"/}
  if [ -f "$dest" ] && cmp -s "$src" "$dest"; then
    echo "unchanged  $rel"
    return 0
  fi
  if [ -e "$dest" ] && [ "$FORCE" -ne 1 ]; then
    echo "skipped    $rel (exists and differs; use --force to overwrite)"
    CONFLICT=1
    return 0
  fi
  verb=installed; [ -e "$dest" ] && verb=replaced
  mkdir -p "$(dirname "$dest")"
  cp "$src" "$dest"
  chmod "$mode" "$dest"
  printf '%-10s %s\n' "$verb" "$rel"
}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# Point templates at the chosen bin dir.
render() { sed "s#scripts/accept#$BIN_DIR/accept#g" "$1" > "$2"; }

put "$SRC/bin/accept" "$TARGET/$BIN_DIR/accept" 755
for f in accept-eval accept-wire; do
  if [ -f "$SRC/bin/$f" ]; then
    put "$SRC/bin/$f" "$TARGET/$BIN_DIR/$f" 755
  else
    echo "missing    $BIN_DIR/$f (not in this copy of acceptance-optimizer)"
  fi
done

if [ "$HOOK" -eq 1 ]; then
  if hooks=$(git -C "$TARGET" rev-parse --git-path hooks 2>/dev/null); then
    case "$hooks" in /*) ;; *) hooks="$TARGET/$hooks" ;; esac
    render "$SRC/templates/pre-push" "$TMP/pre-push"
    put "$TMP/pre-push" "$hooks/pre-push" 755
  else
    echo "skipped    pre-push hook ($TARGET is not a git repository)"
    CONFLICT=1
  fi
fi

if [ "$WORKFLOW" -eq 1 ]; then
  render "$SRC/templates/github/accept.yml" "$TMP/accept.yml"
  put "$TMP/accept.yml" "$TARGET/.github/workflows/accept.yml"
fi

if [ -n "$SKILL_DIR" ]; then
  for sk in acceptance accept-setup; do
    put "$SRC/skills/$sk/SKILL.md" "$TARGET/${SKILL_DIR%/}/$sk/SKILL.md"
  done
fi

if [ "$AGENTS" -eq 1 ]; then
  if [ -f "$TARGET/AGENTS.md" ] && grep -q "## Acceptance testing" "$TARGET/AGENTS.md"; then
    echo "unchanged  AGENTS.md (already has an Acceptance testing section)"
  else
    [ -s "$TARGET/AGENTS.md" ] && printf '\n' >> "$TARGET/AGENTS.md"
    render "$SRC/templates/AGENTS.fragment.md" "$TMP/agents.md"
    cat "$TMP/agents.md" >> "$TARGET/AGENTS.md"
    echo "appended   AGENTS.md"
  fi
fi

echo "next: cd $TARGET && $BIN_DIR/accept scan && $BIN_DIR/accept plan"
exit "$CONFLICT"
