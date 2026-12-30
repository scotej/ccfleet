# Setup

## The first machine

```sh
gh auth login
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh
```

The installer puts `ccfleet` in `~/.local/bin`, checks it against the checksum of
the release and starts `ccfleet setup`. If that folder is not on your PATH, it says
so. It does not use sudo.

Setup asks:

1. which private repo holds your usage data (default: `ccfleet-data` in your account)
2. what to call this device
3. how often to share its usage (default: every hour)

If other accounts on the computer have usage of their own, it also asks whether to
[count those](shared-machines.md). Then it shows a summary, where you can switch
between the full and lite edition. No repo, timer or data is created before you
confirm.

If the GitHub CLI is logged in, setup runs `gh auth setup-git`, so that git can use
that login. Without it, the first push would fail.

Run `ccfleet setup` again at any time to change your answers.

To read the installer before you run it:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh -o install.sh
less install.sh
sh install.sh
```

## Without questions

Every question has an option. `--yes` takes the default for the rest:

```sh
ccfleet setup --yes --repo you/ccfleet-data --device laptop --sync hourly
```

| Option | |
|---|---|
| `--yes` | do not ask; use defaults for what is not given |
| `--repo OWNER/NAME` | the private data repo; it is created if it does not exist |
| `--local` | this computer only, without GitHub |
| `--device NAME` | what to call this device; default: its host name |
| `--sync WHEN` | `manual`, `30` (minutes), `hourly`, `360` (minutes) or `daily`; default: `hourly`, or what is already set |
| `--currency CODE` | such as `AUD`; default: the currency of your region, or US dollars |
| `--lite`, `--full` | the edition; default: chosen from the machine |
| `--hash-projects` | store codes instead of [project folder names](privacy.md#project-names) |
| `--no-auto-update` | stay on this version until you run `ccfleet update` |

The installer passes these on, and has two of its own: `--version X.Y.Z` installs
that release and stays on it, and `--no-setup` only installs the file.

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --yes --repo you/ccfleet-data
```

Without a terminal and without `--yes`, the installer installs the file and stops.

You can run the installer again. On a machine that is already set up it installs
the latest release and syncs, without asking anything.

## The next machine

On a machine that is set up:

```sh
ccfleet invite
```

It prints the install line with your repo filled in. On the new machine, run
`gh auth login` first, then that line. Setup clones the repo, adds this device's
usage and pushes it. If another machine already has the name you chose, this one
gets a number after it. A machine that is set up again keeps its name and history.

## Full and lite

| | full | lite |
|---|---|---|
| Collects and syncs usage | yes | yes |
| Dashboard, reports, graphs | yes | no |
| Needs ccusage | yes | no |
| Data kept on disk | every device's | its own only |

Setup picks one and shows it before anything is installed. macOS, Windows, and
Linux with a desktop get full. Linux without a desktop, or with less than 1 GB of
memory, gets lite. To change it:

```sh
ccfleet edition          # which one this is, and why
ccfleet edition lite
ccfleet edition full     # fetches the other devices' data
ccfleet edition auto     # back to the automatic choice
```

Both are the same file and update together. On a lite device the other devices'
folders are only hidden from its own copy; they stay in the repo. `ccfleet` without
a command prints the sync status there.

## One computer, without GitHub

```sh
ccfleet setup --yes --local
```

Everything works except sharing. The data stays in a git repo on this computer. To
add more machines later, run `ccfleet setup` again. It creates a repo, or joins the
one your other machines use, and brings along what was collected so far.

## Another git host

ccfleet works with any git remote you can push to. Setup's repo questions are for
GitHub, so use `init` instead. Create an empty private repo, then on each machine,
with a name of its own:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --no-setup
ccfleet init --remote https://git.example.com/you/ccfleet-data.git --device laptop
ccfleet sync
ccfleet autosync hourly
```

git has to be able to push without asking for a password. ccfleet cannot check
whether a repo on another host is private, so check that yourself.

## Remove it

```sh
ccfleet uninstall
```

It lists what it will remove and asks first; `--yes` skips the question. It removes
the timers, the program, the settings, the logs and the cache. These stay:

- your usage data in `~/.local/share/ccfleet/data`. `--purge` deletes that copy too,
  but refuses while it holds usage that is not in your repo.
- your GitHub repo, with this device's history. Delete the repo on GitHub if you no
  longer want it.
- your transcripts and your other machines.

## Requirements

- Python 3.9 or newer and git. ccfleet is one file without dependencies.
- The [GitHub CLI](https://cli.github.com), logged in, to join machines through GitHub.
- ccusage 20.0.48 or newer on machines that show reports. If there is none, setup
  downloads the official build (about 7 MB) for ccfleet's own use.
- To read Codex sessions that Codex has compressed: Python 3.14, or the `zstd`
  command.
- macOS or Linux. WSL counts as Linux. On Windows itself, commands and tables work,
  but there is no dashboard and no timer, and the installer needs a POSIX shell.
