# Syncing

## What happens

Two jobs run on each machine:

- **Capture**, every 5 minutes: copies new usage records into this device's folder on
  this machine. It uses no network, git or ccusage.
- **Sync**, on the schedule you chose: captures, fetches the other machines' commits,
  then commits and pushes its own.

Each device writes only in `devices/<its name>/` of the data repo, so two machines that
sync at the same moment do not conflict.

`ccfleet sync` runs one now. `--no-push` keeps the commit on this machine.

## Change the schedule

```sh
ccfleet autosync hourly
ccfleet autosync daily --at 09:30
ccfleet autosync 360                    # minutes
ccfleet autosync hourly --capture 15    # captures every 15 minutes
ccfleet autosync hourly --capture off
ccfleet autosync off                    # removes the timers
```

`ccfleet autosync` without a time means every 30 minutes. Possible intervals are 5, 10,
15, 20, 30, 60, 120, 180, 240, 360, 480, 720 and 1440 minutes. Times are local.

With `manual` or `off` there are no captures either: only `ccfleet sync` collects.
Sessions that an agent deletes before you run it are lost.

| System | Timer | If a run was missed |
|---|---|---|
| macOS | launch agents, `com.ccfleet.sync` and `com.ccfleet.capture` | after sleep, when the Mac wakes; if it was off, at the next time |
| Linux with systemd | user timers, `ccfleet-sync` and `ccfleet-capture` | soon after the machine is back |
| otherwise | cron | at the next time |

macOS shows a notification about background items. Launch agents run in your login
session, where git can use the GitHub login in your keychain; cron cannot. On a Mac
where nobody is logged in to the desktop, ccfleet falls back to cron.

On Linux, systemd user timers run only while you are logged in. On a server, turn that
off once:

```sh
loginctl enable-linger
```

When you turn a schedule on, launchd or systemd runs the first sync at once, and ccfleet
tells you if it failed.

## Sessions that were deleted

Claude Code deletes old sessions, and sub-agent transcripts often within a day or two.
Once a record has been captured, it stays: ccfleet never removes usage from the data
repo because the original is gone. A session that is created and deleted between two
captures is missed.

If you moved sessions or have a backup, add them:

```sh
ccfleet capture --from ~/old-laptop-backup
ccfleet sync
```

Give it the folder that holds `projects` (Claude Code) or `sessions` (Codex), or a home
folder with `.claude` or `.codex` in it. It changes nothing there. Records you already
have are not added twice, so running it again is safe. The usage is added to the device
you run it on. ZCode databases cannot be added this way.

## Offline

Being offline is not an error. The sync commits on this machine and exits normally, and
the next one that gets through pushes everything:

```
offline: 3 syncs banked here since 2026-12-12T09:14:44Z, they go up on the next sync
  reason: fatal: unable to access '...': Could not resolve host: github.com
```

A push that is refused, because of a revoked login for example, does fail, and
`ccfleet status` says why. After three days offline, `status` lists that as a problem too.

## Is it working?

```sh
ccfleet status
```

```
last sync: 2026-12-30T09:00:09Z
schedule:  launchd, sync and capture
captured:  2026-12-30T09:55:00Z
health:    OK
```

Under `health` is one line for each thing that needs attention: a run that failed or never
finished, files that could not be read, a push that was refused, a timer that stopped. The
dashboard shows `▲ Syncing needs attention` as well. `ccfleet status --json` has the same
under `health.problems`.

One damaged line or unreadable file does not stop a sync. Everything else is copied and
pushed. The run then names what it could not read, exits with an error, and tries that
file again next time.

Timed runs write to `~/.local/state/ccfleet/ccfleet.log`. The log is cut back when it
passes 256 KB and stays on the machine. A run that takes over an hour is stopped, and the
next one carries on.

## The data repo

The repo is at `~/.local/share/ccfleet/data`. Between syncs it holds captured records that
are not committed yet, and for deleted sessions they are the only copy. Do not run
`git stash`, `git clean` or `git checkout .` there.

- `ccfleet sync --rebuild` reads all original files again and adds what is missing. It never
  removes usage. Use it after you change the source folders.
- The repo grows as you use your agents. Repeated records are left out, and a machine that joins
  downloads only the current files, not their old versions.
- It is an ordinary git repo. Its history has earlier versions of every file, but anyone who can
  push to it can also rewrite it.
- When a new version of ccfleet stores data differently, each device converts its own folder
  on its next sync. `ccfleet compact` does it for devices that have been silent for 30 days.
