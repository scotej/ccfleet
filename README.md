# ccfleet

[![Tests](https://img.shields.io/github/actions/workflow/status/scotej/ccfleet/tests.yml?branch=main&style=flat-square&label=tests)](https://github.com/scotej/ccfleet/actions/workflows/tests.yml)
[![Release](https://img.shields.io/github/v/release/scotej/ccfleet?style=flat-square)](https://github.com/scotej/ccfleet/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-57ab5a?style=flat-square)](LICENSE)

See what your coding agents use, across all your machines, in one terminal dashboard.

[ccusage](https://github.com/ccusage/ccusage) reports the usage of the
computer you run it on. ccfleet adds your other computers. Each one copies the
token counts of its Claude Code, Codex and ZCode sessions into a private GitHub
repo that you own, and ccusage counts and prices all of them together. Your
prompts and code stay where they are.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.png">
  <img alt="The ccfleet dashboard: spend per day as a bar chart, a list of days, and the tokens and models of the selected day" src="docs/images/dashboard-light.png">
</picture>

## Try it without installing

In bash or zsh:

```sh
python3 <(curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/ccfleet) demo
```

This opens the dashboard with made-up data. None of your own usage is read or
sent. Press `?` for the keys, `$` to change the currency and `q` to quit.

## Install

```sh
gh auth login      # once, if the GitHub CLI is not logged in yet
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh
```

This puts one file in `~/.local/bin`, checks it against the checksum of the
release and asks a few questions. Press Enter at each to get a new private repo
called `ccfleet-data` and a sync every hour. It does not use sudo.

Then run `ccfleet`.

To answer the questions in advance, put options after `sh -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --yes
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --yes --local
```

`--yes` takes the defaults. `--local` uses ccfleet on this computer only, without
GitHub. [All options](docs/setup.md)

## Add your next machine

`ccfleet invite` prints the line to run there, with your repo filled in:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --repo you/ccfleet-data
```

Run `gh auth login` on that machine first.

## What leaves the machine

Only what is needed to count tokens and money, and only to your own private repo.
Setup refuses a public one.

| Copied to your repo | Never copied |
|---|---|
| Token counts, model names, times | Prompts, replies and thinking |
| Message, request and session ids | Tool calls and their output |
| Project folder names (can be hashed) | Code and file contents |
| Device name, system, versions, a hash of the machine | Git branches, your git name and email |
| Codex account token totals (can be turned off) | Credentials and account email |

Project folder names contain the path of the project, such as
`-home-you-work-shop`. Install with `--hash-projects` to store codes instead.
[Privacy](docs/privacy.md) lists every field and each server that is contacted.

## Full and lite

A server usually only has to report in. Linux without a desktop gets the lite
edition by itself: it collects and syncs, and leaves out the dashboard, ccusage
and the other machines' data. Everything else gets the full edition. Both are the
same file. Choose with `--lite` or `--full` when installing, or later with
`ccfleet edition lite` or `ccfleet edition full`.

## Commands

| Command | |
|---|---|
| `ccfleet` | the dashboard |
| `ccfleet daily` | a table; also `weekly`, `monthly`, `session` and `blocks` |
| `ccfleet daily --json` | the same numbers for scripts |
| `ccfleet graph lifetime` | spend since the first recorded day |
| `ccfleet sync` | share this machine's usage now |
| `ccfleet status` | is everything syncing, and what needs attention |
| `ccfleet doctor` | check the copied numbers against the originals |
| `ccfleet settings` | currency, schedule, folders and preferences |
| `ccfleet update` | install a new release now; otherwise it is checked once a day |

`ccfleet help` lists them all.

## Let your agent set it up

Every question has a flag, and `status`, `devices` and the reports print JSON.
Point your agent at [docs/agents.md](docs/agents.md).

## How it works

- A timer copies new usage records on each machine every 5 minutes. Claude Code
  deletes old sessions, and this way they still count.
- A second timer commits and pushes them to your repo. A machine that is offline
  keeps its commits until the next sync.
- Each machine writes only its own folder in the repo.
- Reports run ccusage over the folders of all machines at once. A session that is
  on two machines is counted once. ccfleet does no pricing of its own.

More in [Syncing](docs/syncing.md) and [Accuracy](docs/accuracy.md).

## ccfleet and ccusage

[ccusage](https://github.com/ccusage/ccusage) by ryoppippi and its contributors
does all the counting and pricing. If you use one computer, it may be all you need.
ccfleet collects from several machines, keeps what the agents delete, and adds the
dashboard. Costs are estimates at API prices, not your subscription bill.

For the limits and cost of the session you are in, see
[track-usage](https://github.com/scotej/track-usage), a status line for Claude Code.

ccfleet is unofficial. It is not affiliated with Anthropic, OpenAI or ccusage.

## Requirements

- macOS or Linux, including WSL. On Windows itself there is no dashboard and no
  timer; the tables and a manual `ccfleet sync` work.
- Python 3.9 or newer, and git. Nothing is installed with pip.
- For more than one machine: a GitHub account and the
  [GitHub CLI](https://cli.github.com).
- ccusage, for reports. Setup downloads a private copy if you do not have it.

## Uninstall

```sh
ccfleet uninstall
```

This removes the timers, the settings and the program. It keeps the local copy of
your usage data; add `--purge` to delete that too. Your GitHub repo is not touched.

## Documentation

- [Setup](docs/setup.md): every option, servers, other git hosts
- [Dashboard](docs/dashboard.md) and [reports](docs/reports.md)
- [Syncing](docs/syncing.md) and [updating](docs/updating.md)
- [Privacy](docs/privacy.md) and [accuracy](docs/accuracy.md)
- [Configuration](docs/configuration.md) and [troubleshooting](docs/troubleshooting.md)
- [Everything else](docs/README.md)

Released under the [MIT License](LICENSE).
