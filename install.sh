#!/bin/sh
# Install or update Cartographer with one command (macOS, Linux, WSL, Git Bash).
#
#   curl -fsSL https://raw.githubusercontent.com/Byronz123/cartographer/main/install.sh | sh
#   curl -fsSL .../install.sh | sh -s -- --project .              # also set up this project's agents
#   curl -fsSL .../install.sh | sh -s -- --project . --agents all --enforce
#
# Options:
#   --dir DIR        where the skill goes (default: ~/.claude/skills/cartographer)
#   --project PATH   install into PATH/.agents/skills/cartographer instead and write the
#                    rules for the agents that project uses (install_agents.py)
#   --agents LIST    with --project: agents to set up (default: auto; "all" for every one)
#   --enforce        with --project: also add the Claude Code hooks that enforce the Laws
#   --ref REF        tag or branch to install (default: the latest release)
#
# Needs git and Python 3.8+. Never uses sudo; only touches the skill folder and, with
# --project, the agent rule files install_agents.py names (its --remove undoes them).
set -eu

REPO="${CARTOGRAPHER_REPO:-https://github.com/Byronz123/cartographer.git}"
DIR=""
PROJECT=""
AGENTS="auto"
ENFORCE=""
REF=""

die() { printf 'cartographer install: %s\n' "$1" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) [ $# -ge 2 ] || die "--dir needs a folder"; DIR="$2"; shift 2 ;;
    --project) [ $# -ge 2 ] || die "--project needs a folder"; PROJECT="$2"; shift 2 ;;
    --agents) [ $# -ge 2 ] || die "--agents needs a list"; AGENTS="$2"; shift 2 ;;
    --enforce) ENFORCE="--enforce"; shift ;;
    --ref) [ $# -ge 2 ] || die "--ref needs a tag or branch"; REF="$2"; shift 2 ;;
    -h|--help)
      printf 'Usage: install.sh [--dir DIR] [--project PATH [--agents LIST] [--enforce]] [--ref REF]\n'
      printf 'Details: https://github.com/Byronz123/cartographer#install\n'
      exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

command -v git >/dev/null 2>&1 || die "git is required"
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 &&
     "$cand" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
    PY="$cand"; break
  fi
done
[ -n "$PY" ] || die "Python 3.8 or newer is required"

if [ -n "$PROJECT" ]; then
  [ -d "$PROJECT" ] || die "project folder not found: $PROJECT"
  PROJECT=$(cd "$PROJECT" && pwd)
  [ -n "$DIR" ] || DIR="$PROJECT/.agents/skills/cartographer"
fi
[ -n "$DIR" ] || DIR="${HOME:?HOME is not set}/.claude/skills/cartographer"

if [ -z "$REF" ]; then
  REF=$(git ls-remote --tags --refs "$REPO" 'v*' 2>/dev/null | sed 's|.*refs/tags/||' |
        sort -t. -k1.2,1n -k2,2n -k3,3n 2>/dev/null | tail -n 1) || REF=""
  [ -n "$REF" ] || REF="main"
fi

if [ -d "$DIR/.git" ]; then
  printf 'Updating %s to %s\n' "$DIR" "$REF"
  git -C "$DIR" fetch -q --depth 1 origin "$REF" || die "could not fetch $REF"
  git -C "$DIR" checkout -q --detach FETCH_HEAD || die "local changes in $DIR block the update"
elif [ -e "$DIR" ] && [ -n "$(ls -A "$DIR" 2>/dev/null)" ]; then
  die "$DIR exists and is not a Cartographer clone; move it away or pass --dir"
else
  printf 'Installing Cartographer %s into %s\n' "$REF" "$DIR"
  mkdir -p "$(dirname "$DIR")"
  git -c advice.detachedHead=false clone -q --depth 1 --branch "$REF" "$REPO" "$DIR" ||
    die "could not clone $REPO at $REF"
fi

"$PY" "$DIR/scripts/map_workspace.py" --version || die "the installed scripts do not run with $PY"

if [ -n "$PROJECT" ]; then
  # shellcheck disable=SC2086  # ENFORCE is one flag or empty
  "$PY" "$DIR/scripts/install_agents.py" --project "$PROJECT" --agents "$AGENTS" $ENFORCE
fi

printf '\nDone. Start your agent in a project and give it a task: it loads %s/SKILL.md.\n' "$DIR"
if [ -z "$PROJECT" ]; then
  printf 'Other agents (Cursor, Copilot, Codex, Gemini, Cline): run again with --project <path>.\n'
fi
