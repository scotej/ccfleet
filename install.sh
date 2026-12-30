#!/bin/sh
# Install or update ccfleet:
#
#   curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh
#
# It puts one file in ~/.local/bin, checks it against the release's checksum and
# starts setup. No sudo. Options go after `sh -s --`:
#
#   --lite | --full        choose the edition (servers get lite by themselves)
#   --version X.Y.Z        install that release and stay on it: no automatic updates
#   --no-setup             only install the file
#   anything else          is passed to `ccfleet setup`, for example
#                          --yes --repo me/ccfleet-data   or   --yes --local
#
# Safe to run again: on a machine that is already set up it updates and syncs.
set -eu

fail() { echo "ccfleet: $*" >&2; exit 1; }

download() {
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 2 "$1" -o "$2"
  elif command -v wget >/dev/null 2>&1; then wget -q "$1" -O "$2"
  else fail "needs curl or wget"; fi
}

# Everything is in a function, so a download cut short runs nothing.
main() {
  releases="${CCFLEET_RELEASES_URL:-https://github.com/scotej/ccfleet/releases}"
  bin="${HOME}/.local/bin"
  config="${HOME}/.config/ccfleet/config.json"
  from="latest/download" edition="" setup=yes answers="" pinned=""
  # Setup options are collected in "$@": what is ours is taken out of it.
  count=$#
  while [ "$count" -gt 0 ]; do
    option=$1; shift; count=$((count - 1))
    case "$option" in
      --version) [ "$count" -gt 0 ] || fail "--version needs a number"
                 pinned="${1#v}"; from="download/v${pinned}"; shift; count=$((count - 1))
                 set -- "$@" --no-auto-update ;;
      --no-setup) setup=no ;;
      --lite|--full) edition="${option#--}"; set -- "$@" "$option" ;;
      --yes) answers=yes; set -- "$@" "$option" ;;
      *) set -- "$@" "$option" ;;
    esac
  done

  command -v git >/dev/null 2>&1 || fail "needs git: https://git-scm.com"
  command -v python3 >/dev/null 2>&1 || fail "needs Python 3.9 or newer: https://python.org"
  python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' || fail "needs Python 3.9 or newer, this is $(python3 -V)"

  mkdir -p "$bin"
  tmp=$(mktemp -d "${bin}/.ccfleet.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT INT TERM
  download "${releases}/${from}/release.json" "${tmp}/release.json" || fail "could not reach ${releases}"
  download "${releases}/${from}/ccfleet" "${tmp}/ccfleet" || fail "could not download ccfleet"
  python3 -I - "$tmp" <<'CHECK' || fail "the download does not match its checksum; nothing was installed"
import hashlib, json, sys
folder = sys.argv[1]
with open(folder + "/release.json") as listed, open(folder + "/ccfleet", "rb") as tool:
    release, data = json.load(listed), tool.read()
if hashlib.sha256(data).hexdigest() != release["sha256"]:
    sys.exit(1)
print("ccfleet %s" % release["version"])
CHECK
  chmod 755 "${tmp}/ccfleet"
  mv -f "${tmp}/ccfleet" "${bin}/ccfleet"
  rm -rf "$tmp"
  trap - EXIT INT TERM

  [ "$setup" = yes ] || return 0

  # Under `... | sh` this script is stdin, so give the setup menus the terminal.
  if [ -c /dev/tty ] && (exec </dev/tty) 2>/dev/null; then
    exec </dev/tty
    answers=yes
  fi
  if [ -f "$config" ] && [ -n "$pinned" ] && [ $# -eq 1 ]; then
    echo "This machine is already set up. To stay on ${pinned}, turn off automatic updates in ccfleet settings."
    return 0
  fi
  if [ -f "$config" ] && [ $# -eq 0 ] || { [ -f "$config" ] && [ -n "$edition" ] && [ $# -eq 1 ]; }; then
    [ -z "$edition" ] || "${bin}/ccfleet" edition "$edition"
    echo "This machine is already set up; syncing."
    exec "${bin}/ccfleet" sync
  fi
  if [ -z "$answers" ]; then
    echo "Installed. Next: ${bin}/ccfleet setup   (or, without questions: ccfleet setup --yes)"
    return 0
  fi
  exec "${bin}/ccfleet" setup "$@"
}

main "$@"
