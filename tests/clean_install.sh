#!/bin/sh
# What a new user does, on a machine with nothing on it. Run in a container:
#   docker run --rm -v "$PWD:/src:ro" alpine sh /src/tests/clean_install.sh
set -eu

if command -v apk >/dev/null; then apk add -q python3 git curl
else apt-get update -qq && apt-get install -qq -y python3 git curl >/dev/null; fi

export HOME=/tmp/home CCFLEET_RELEASES_URL=file:///tmp/releases
mkdir -p "$HOME/.claude/projects/demo" /tmp/src
cp -R /src/ccfleet /src/install.sh /src/tests /tmp/src/
printf '## [%s]\n\ntest\n' "$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' /src/ccfleet)" > /tmp/src/CHANGELOG.md
python3 /tmp/src/tests/release.py "v$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' /src/ccfleet)" /tmp/releases/latest/download
printf '%s\n' '{"type":"assistant","timestamp":"2026-01-02T03:04:05Z","requestId":"r","sessionId":"s","message":{"id":"m","model":"claude-opus-4-5","content":[{"type":"text","text":"SECRET"}],"usage":{"input_tokens":1000,"output_tokens":500}}}' \
  > "$HOME/.claude/projects/demo/s.jsonl"

step() { echo; echo "== $*"; }
ccfleet="$HOME/.local/bin/ccfleet"

step "install and set up without GitHub"
sh /src/install.sh --yes --local --device box --sync manual
"$ccfleet" status --json > /tmp/status.json
python3 - <<'CHECK'
import json
status = json.load(open("/tmp/status.json"))
assert status["configured"] and status["edition"] == "lite", status
assert [d["deviceId"] for d in status["devices"]] == ["box"], status
CHECK

step "nothing private was stored"
if grep -r SECRET "$HOME/.local/share/ccfleet"; then exit 1; fi

step "become a full device and read a report"
"$ccfleet" edition full
"$ccfleet" daily --json --offline > /tmp/daily.json
python3 - <<'CHECK'
import json
total = json.load(open("/tmp/daily.json"))["totals"]["totalTokens"]
assert total == 1500, total
CHECK
"$ccfleet" doctor
"$ccfleet" demo | head -5

step "install again: updates and syncs"
sh /src/install.sh

step "uninstall"
"$ccfleet" uninstall --yes
test ! -e "$ccfleet"
test -d "$HOME/.local/share/ccfleet/data/devices/box"
echo; echo "clean install works"
