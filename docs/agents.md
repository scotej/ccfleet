# Setting up ccfleet with a coding agent

This page is for Claude Code, Codex and other agents that install, check or
remove ccfleet for their user. Every step works without a terminal and without
prompts. To answer questions about usage afterwards, use the
[ccfleet skill](../skills/ccfleet/SKILL.md).

Paste this into your agent:

> Set up ccfleet on this computer for me. First read
> https://raw.githubusercontent.com/scotej/ccfleet/main/docs/agents.md and
> follow it. Look at what is already here, then tell me your plan and wait for
> my answer before you create a GitHub repo, join an existing one or schedule
> anything. Do not open my transcripts and do not handle my GitHub token. When
> you are done, check it with `ccfleet status --json`, tell me what was set up,
> and how to open the dashboard.

## What setup does

ccfleet reads the usage records of Claude Code, Codex and ZCode on this machine
and shows them, together with those of the user's other machines. To join
machines it uses a private GitHub repo that belongs to the user. Only billing
fields go there: times, model names, token counts, ids and project folder names.
[Privacy](privacy.md) has the full list, and says which servers are contacted.

On this machine, setup:

- puts one file at `~/.local/bin/ccfleet`;
- keeps settings in `~/.config/ccfleet`, logs and state in
  `~/.local/state/ccfleet`, and usage data in `~/.local/share/ccfleet/data`;
- downloads [ccusage](https://github.com/ccusage/ccusage), which does the
  counting, if the machine has none (full edition only);
- with GitHub, runs `gh auth setup-git`, so that `git` can use the `gh` login;
- adds a schedule for this account: launchd on macOS, systemd user timers on
  Linux, cron where neither works. No sudo.

It needs `git`, Python 3.9 or newer, and `curl` or `wget`. The installer is a
POSIX shell script for macOS, Linux and WSL.

## 1. Look, without changing anything

```sh
~/.local/bin/ccfleet status --json     # already installed?
gh auth status                         # exit 0: logged in to GitHub
gh api user --jq .login                # the account name
```

If `ccfleet` is there and reports `"configured": true`, it is already set up. Go
to [Check](#4-check), and do not run setup again unless the user wants to change
something.

If `gh` is logged in, look for an existing fleet. The default name is
`ccfleet-data`; the user may have chosen another. On a machine that is already
in the fleet, `ccfleet status --json` has the name in `repo`.

```sh
gh repo view you/ccfleet-data --json visibility --jq .visibility
```

| Result | Meaning |
|---|---|
| `PRIVATE` | The repo exists. Setup would join it. |
| exit 1 | No such repo, or no access. Setup would create it, private. |
| `PUBLIC` | Setup refuses it. Usage data needs a private repo. |

If it exists, see which device names are taken. If you pick one that another
machine uses, setup adds a number and prints the name it chose.

```sh
gh api repos/you/ccfleet-data/contents/devices --jq '.[].name'
```

If `gh` is missing or logged out, the user has two choices. They can run
`gh auth login` themselves, or start with this computer only (`--local`) and
connect GitHub later. Do not ask for a token and do not log in for them.

## 2. Ask

Tell the user what you found and what you suggest, and wait for a yes. These
need their consent:

| Step | What to say |
|---|---|
| Creating a repo | Its name, that it is private, and that usage records will be pushed to it. |
| Joining an existing fleet | Which repo, and that this machine will add its records to it. |
| A schedule | How often it shares usage. Between syncs it also looks for new records every 5 minutes, on this machine only, so that sessions deleted in the meantime still count. |
| Installing from the internet | The install line below. |
| Counting other accounts on this machine | Off unless they ask. Setup with `--yes` never turns it on. |

Also ask for a device name if the hostname is not one they would recognise.
`laptop`, `desktop` or `home-server` are good names.

Two settings are worth mentioning if privacy matters to them. Make them before the
first sync (see [below](#settings-to-make-before-the-first-sync)):

- `hashProjectNames`: project folder names are replaced by codes. Setup has
  `--hash-projects` for it.
- `syncCodexAnalytics`: set to `false` to leave out the account totals from
  Codex's Profile page.

## 3. Install and set up

Install the file only:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --no-setup
```

To read the script before running it:

```sh
curl -fsSLO https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh
sh install.sh --no-setup
```

It prints the version, for example `ccfleet 1.11.0`. A download that does not
match its checksum is not installed. `~/.local/bin` may not be on `PATH` yet, so
use the full path until it is.

Then run setup with the answers. Always pass `--yes`, and always say which repo:
`--yes` alone creates or joins `LOGIN/ccfleet-data`.

With GitHub. It joins the repo if it exists, and creates it, private, if not:

```sh
~/.local/bin/ccfleet setup --yes --repo you/ccfleet-data --device laptop --sync hourly
```

Or on this computer only. The usage data then stays on it:

```sh
~/.local/bin/ccfleet setup --yes --local --device laptop --sync hourly
```

| Option | Values |
|---|---|
| `--repo OWNER/NAME` or `--local` | one of the two |
| `--device NAME` | default: the hostname |
| `--sync` | `manual`, `30` (minutes), `hourly`, `360` (minutes) or `daily`. With `--yes` the default is `hourly`. |
| `--lite` or `--full` | default: decided from the machine |
| `--currency CODE` | for tables and the dashboard, such as `EUR`. Default: the currency of the region, or US dollars. JSON is always in US dollars. |

With `manual` nothing runs between syncs. Sessions that an agent deletes before the
next `ccfleet sync` are then not counted.

**Servers.** Lite collects and syncs, and has no dashboard or reports. Linux
without a desktop, or with less than 1 GB of memory, gets it by itself.
`~/.local/bin/ccfleet edition` says what this machine would get and why, also
before setup.

Setup prints its plan, does it, syncs once, and ends with `ready` and exit code
0. On a server with systemd it may add a note about `loginctl enable-linger`:
without it, user timers stop when the user logs out. Tell the user; do not turn
it on yourself.

### Settings to make before the first sync

Install with `--no-setup`, write the settings, then run setup:

```sh
mkdir -p ~/.config/ccfleet
echo '{"hashProjectNames": true, "syncCodexAnalytics": false}' > ~/.config/ccfleet/config.json
```

Do this only if that file does not exist yet. Otherwise edit it, and keep every
other key. [Configuration](configuration.md) lists them all.

## 4. Check

```sh
~/.local/bin/ccfleet status --json
```

It always exits 0 and prints one JSON object, before setup too. This is a
healthy machine, shortened:

```json
{
  "version": "1.11.0",
  "configured": true,
  "edition": "full",
  "deviceId": "laptop",
  "repo": "you/ccfleet-data",
  "ccusage": "20.1.7",
  "dataDir": "/home/you/.local/share/ccfleet/data",
  "health": {
    "problems": [],
    "running": false,
    "held": {},
    "lastSyncStarted": "2026-12-30T10:32:07Z",
    "lastSyncFinished": "2026-12-30T10:32:07Z",
    "lastSyncOk": "2026-12-30T10:32:07Z",
    "lastCaptureOk": "2026-12-30T10:35:02Z",
    "lastPushOk": "2026-12-30T10:32:07Z",
    "lastPushFailure": null,
    "syncMinutes": 60,
    "captureMinutes": 5,
    "schedule": {"backend": "systemd", "sync": true, "capture": true, "duplicate": false},
    "log": "/home/you/.local/state/ccfleet/ccfleet.log"
  },
  "devices": [
    {
      "deviceId": "laptop",
      "deviceName": "laptop",
      "thisDevice": true,
      "removed": false,
      "edition": "full",
      "lastSync": "2026-12-30T10:32:07Z",
      "ccfleetVersion": "1.11.0",
      "ccusageVersion": "20.1.7",
      "platform": "Linux x86_64"
    }
  ]
}
```

| Field | How to read it |
|---|---|
| `configured` | `false`: installed, not set up. `health` is then `null` and `devices` empty. |
| `repo` | Empty for a machine that is not connected to GitHub. |
| `health.problems` | One sentence for each thing that needs attention. Empty means all is well. Show them to the user as they are; most name the fix. |
| `health.lastSyncOk` | The last sync that ended well. `null`: none has. |
| `health.lastPushOk` | When usage last reached GitHub. `null` with `--local`. |
| `health.lastPushFailure` | The last failed push, also after a later one worked. `kind: "offline"` is normal: the records go up with the next sync. |
| `health.schedule` | What is installed. `backend` is `launchd`, `systemd`, `cron` or `null`. All `false` is right for `--sync manual`. |
| `health.held` | Files that could not be read, with the reason. They are tried again. |
| `devices` | Every machine, as of this machine's last sync or report. A lite machine lists only itself. `removed: true` is one the user [retired](dashboard.md#retired-devices): leave it out when you look for machines that stopped syncing. Its usage still counts. |

Times are UTC. Setup is good when `configured` is `true`, `problems` is empty,
`lastSyncOk` is set, `lastPushOk` is set if there is a `repo`, and
`schedule.sync` is `true` unless the user chose `manual`.

On a full machine, one more check compares the collected records with the
transcripts:

```sh
~/.local/bin/ccfleet doctor        # ends with "verdict: PASS", exit 0
```

Then tell the user what to run: `ccfleet` opens the dashboard, `ccfleet demo`
shows it with made-up data, and `ccfleet invite` prints the line for their next
machine.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done. Also a sync that was offline (its commits wait for the next one), and an `uninstall` that was cancelled because nobody answered. |
| 1 | Failed or refused. The reason is on stderr and starts with `ccfleet:`. |
| 2 | ccusage did not accept a report option. |
| 130 | Interrupted. |

A `sync` that exits 1 because of a refused push or an unreadable file has still
saved everything it could read on this machine.

With `--json`, stdout is only JSON. Notes and warnings go to stderr, so do not
merge the two.

## Later

| To | Run |
|---|---|
| Share new usage now | `ccfleet sync` |
| Change the schedule | `ccfleet autosync hourly`, `ccfleet autosync 30`, `ccfleet autosync daily --at 03:00` or `ccfleet autosync off` |
| Switch edition | `ccfleet edition lite`, `ccfleet edition full` or `ccfleet edition auto` |
| Print the line that adds another machine | `ccfleet invite` |
| Look for a new release now | `ccfleet update` |
| Add sessions kept somewhere else | `ccfleet capture --from DIR`, then `ccfleet sync`. `DIR` holds `projects` or `sessions`, or a `.claude` or `.codex` folder. |

Running setup again keeps the name, the repo and the schedule unless you give
new ones.

**Updates.** Installations look for a release once a day during a sync and
check it against its checksum. To turn that off, set `"autoUpdate": false` in
`~/.config/ccfleet/config.json`. `ccfleet update` still works by hand.

**From one computer to several.** After `--local`, run setup with `--repo`. It
creates the repo or joins an existing fleet, and shares everything collected so
far.

## Remove

```sh
ccfleet uninstall --yes
```

It removes the schedule, the program, its settings, state and cache. It keeps the usage
data on this machine, the GitHub repo, the transcripts and the other machines.
Without `--yes` and without a terminal it changes nothing and exits 1.

`ccfleet uninstall --purge --yes` also deletes the local copy of the usage data.
It refuses while that copy holds something that is not on GitHub, which is
always so with `--local`. Ask before using `--purge`. Deleting the GitHub repo
deletes the history of every machine; leave that to the user.

## Never

- Create a repo, join one, or schedule anything before the user agreed.
- Make the data repo public, or add other people to it.
- Ask for, print or store a GitHub token.
- Use sudo to install. `ccfleet users` says when collecting other accounts
  would need it.
- Run `ccfleet users on` without being asked. It counts
  [other accounts](shared-machines.md) on the machine.
- Edit, commit, stash, reset or clean anything in `~/.local/share/ccfleet/data`.
  It can hold the only copy of usage whose transcript is gone.
- Delete a device's folder from the repo. It is that machine's history.
- Paste `status --json` or `devices --json` into a public place without taking
  out hostnames, device names, paths and the repo name.

## When something fails

| Message | What to do |
|---|---|
| `not logged in to GitHub` | The user runs `gh auth login`, or use `--local`. |
| `... is public` | Choose or create a private repo. |
| `this device runs the lite edition` | Look at reports on another machine, or run `ccfleet edition full`. |
| `no ccfleet data repo at ...` | It is installed but not set up. Go to step 2. |
| `push failed` | Read the lines after it. If they are about access or authentication, the user runs `gh auth login`. Records stay on this machine and go up with the next sync that works. |
| `could not be fully read` | A file's permissions. `health.held` in `status --json` lists the files. |

More in [Troubleshooting](troubleshooting.md).

## The skill

[`skills/ccfleet`](../skills/ccfleet/SKILL.md) teaches an agent to answer
questions such as "how much did I spend this week and on which model" or "which
machine stopped syncing". To install it for Claude Code, copy the folder from a
clone of this repo:

```sh
mkdir -p ~/.claude/skills
cp -R skills/ccfleet ~/.claude/skills/
```

Or download the one file in it:

```sh
curl -fsSL --create-dirs -o ~/.claude/skills/ccfleet/SKILL.md \
  https://raw.githubusercontent.com/scotej/ccfleet/main/skills/ccfleet/SKILL.md
```

To remove it, delete `~/.claude/skills/ccfleet`.
