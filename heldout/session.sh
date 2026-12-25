#!/bin/bash
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
#
# Starts one session of the trial (README.md, rule 3): a new clone of this repository at one commit, the text of
# prompt.md with the decoder's name put in, and nothing else.
#
#   WORK=<folder> heldout/session.sh <decoder> <commit>
#   WORK=<folder> heldout/session.sh <decoder> again      after a session that broke off: the same text, and the clone
#                                                         as it was left
#
# What a session can reach is a list: its clone, a temporary folder of its own, the long answers of its own tools, the
# programs in $TOOLS, a web search, and a reader for web pages. Its shell has no network. It can't see the rest of the
# home folder, our notes, or another session. All that it does and says goes to $WORK/<decoder>/log.jsonl.
#
# Needs Claude Code 2.1.358 on a Mac, and on the PATH what prompt.md names. SIGROK_CLI and SIGROKDECODE_DIR as in judge.py.
set -eu -o pipefail
P=$1; R=$WORK/$P; ASK=${ASK:-}; TOOLS=${TOOLS:-$HOME/.local}         # ASK: another text, to try the setup
if [ "$2" = again ]; then
  L=$R/log$(( $(ls "$R"/log*.jsonl | wc -l) + 1 ))
else
  [ ! -e "$R" ] || { echo "$R is there already" >&2; exit 1; }
  mkdir -p "$R/tmp"; L=$R/log
  git clone -q "${REPO:-https://github.com/Jhongwe1/nandseq-p}" "$R/clone"; git -C "$R/clone" checkout -q "$2"
fi
R=$(cd "$R" && pwd -P); L=$R/${L##*/}
OWN=$HOME/.claude/projects/$(printf %s "$R/clone" | sed 's/[^A-Za-z0-9]/-/g')       # a PDF that it has fetched, for example
echo "export TMPDIR='$R/tmp' TMP='$R/tmp' TEMP='$R/tmp'" > "$R/env.sh"
python3 - "$R" "$OWN" "$TOOLS" "$HOME" <<'PY'
import json, sys
R, own, tools, home = sys.argv[1:]
mine = [f"{R}/clone", f"{R}/tmp"]
json.dump({
    "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False, "filesystem": {
        "denyRead": [home, "/private/tmp"], "allowRead": [*mine, own, f"{R}/env.sh", tools, f"{home}/.claude/shell-snapshots"],
        "denyWrite": [f"{R}/{n}" for n in ("settings.json", "prompt.txt", "times.txt", "env.sh", *(f"log{k}.jsonl" for k in ("", 2, 3, 4, 5)))]}},
    "permissions": {"allow": ["Bash", "Glob", "Grep", "WebSearch", "WebFetch", "Agent(web-fetch)", *(f"Read(/{p}/**)" for p in (*mine, own)),
                              *(f"{tool}(/{p}/**)" for tool in ("Write", "Edit") for p in mine)]},
    "autoMemoryEnabled": False}, open(f"{R}/settings.json", "w"), indent=1)
PY
cd "$R/clone"
if [ -n "$ASK" ]; then printf '%s\n' "$ASK" > "$R/prompt.txt"; EFFORT=low
else sed '1,/^---$/d' heldout/prompt.md | sed "s/DECODER/$P/g" > "$R/prompt.txt"; EFFORT=max; fi
echo "$(date -u '+%F %T') UTC  begins, ${L##*/}.jsonl" >> "$R/times.txt"
code=0
# through a pipe: a session may write to its own standard output, and that would be the log
env -i HOME="$HOME" USER="$USER" LOGNAME="$USER" SHELL=/bin/zsh LANG=en_US.UTF-8 TERM=dumb PATH="$PATH" VIRTUAL_ENV="${VIRTUAL_ENV:-}" \
  SIGROK_CLI="${SIGROK_CLI:-}" SIGROKDECODE_DIR="${SIGROKDECODE_DIR:-}" CLAUDE_CODE_TMPDIR="$R/tmp" CLAUDE_ENV_FILE="$R/env.sh" \
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.excludesFile GIT_CONFIG_VALUE_0=/dev/null \
  claude -p "$(cat "$R/prompt.txt")" --model claude-opus-5-6 --effort $EFFORT --settings "$R/settings.json" --setting-sources project,local \
  --strict-mcp-config --permission-mode dontAsk --output-format stream-json --verbose < /dev/null 2> "$L.err" | cat > "$L.jsonl" || code=$?
echo "$(date -u '+%F %T') UTC  ends, exit code $code" >> "$R/times.txt"
