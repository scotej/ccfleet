# Notes for agents working on ccfleet

This file is what you need before you change code. The user manual is
[README.md](README.md) and [docs/](docs/README.md). To install or use ccfleet for
someone, read [docs/agents.md](docs/agents.md) instead.

## What this repo is

The tool, and nothing else.

| Path | |
|---|---|
| `ccfleet` | the whole program: one Python 3.9+ file without dependencies |
| `install.sh` | the installer; new users run it straight from `main` |
| `bin/ccusage` | a launcher that opens ccfleet when it is called as `ccusage` |
| `tests/` | unittest suite, `run.py` (runs it in parallel), `release.py` (builds a release), clean-install and Windows checks |
| `docs/`, `llms.txt` | the manual, and its index for language models |
| `skills/ccfleet/` | a skill for answering usage questions with the `--json` commands |
| `.github/workflows/` | tests for every change; the release for every version tag |

**Usage data is never here.** Each user has a private data repo of their own,
made by `ccfleet setup` and cloned to `~/.local/share/ccfleet/data`:

- `devices/<device-id>/` is one machine's mirror of its Claude Code and Codex
  transcripts and ZCode usage rows, stripped to billing fields, plus `meta.json`
  and `codex-analytics/` snapshots;
- `fleet.json` holds settings for the whole fleet;
- `install.sh` and `ccfleet` are there only if the owner ran `ccfleet release`.

Devices sync into that repo by launch agent, systemd timer or cron, so its `main`
moves by itself.

This repo is public. Never commit real usage data, transcripts, device names,
hostnames, project names, email addresses or names of private repos, in tests and
examples either. Make them up: `laptop`, `home-server`, `you/ccfleet-data`.

## Your own installation

If you use ccfleet yourself, `./ccfleet` from a checkout works on the same config,
data repo and timers as the installed copy. Give anything you try a home of its
own, and put stand-ins for the scheduler and `gh` first on `PATH`:

```sh
box=$(mktemp -d)
mkdir "$box/bin"
for name in crontab launchctl systemctl loginctl gh; do
  printf '#!/bin/sh\nexit 1\n' > "$box/bin/$name"
done
chmod +x "$box"/bin/*
export HOME="$box" PATH="$box/bin:$PATH"
./ccfleet setup --yes --local --device laptop --sync manual
./ccfleet status --json
```

A temporary `HOME` alone is not enough. The crontab belongs to the account, and
`setup --sync manual`, `autosync off` and `uninstall` take ccfleet's lines out of it.
`./ccfleet demo` needs no setup and is the quickest way to see the dashboard.

## Invariants

1. **Never upload content.** Only fields needed to count tokens and money
   leave a machine. The strippers (`strip_claude_record`, `strip_codex_record`)
   are allowlists for structure and a denylist only inside Claude's `usage`
   object, so token types that do not exist yet still reach ccusage.
   `strip_zcode_row` is an allowlist throughout, and `safe_id` hashes ids that
   look like a path, URL or text. Codex's `config.toml` can hold credentials and
   is not read.
2. **ccfleet does no pricing.** Every report is ccusage run over the mirrors,
   with `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `ZCODE_HOME` set to comma-joined
   device folders (`fleet_env`). A mirror must make ccusage produce exactly the
   numbers it produces from the original transcripts. `ccfleet doctor` checks
   this for the local device. Two deliberate exceptions: ZCode's `projectPath`
   is not mirrored, and Codex usage without a recorded speed tier is priced as
   standard, where ccusage alone would use today's setting in `config.toml`.
3. **Mirrors are an archive.** They outlive the transcripts (Claude Code
   deletes old sessions), so never regenerate another device's folder from
   sources. Format upgrades rewrite mirror files in place, from the mirror
   (`compact_mirror`). That only works because the strippers return a
   stripped record unchanged; keep it that way.
4. **Each device writes only its own folder**, except `ccfleet compact`, which
   is limited to devices quiet for `STALE_DAYS`. Anything one device says about
   another goes into its own folder too and is merged when read, as
   `removed.json` is (`removal_notes`). Number such notes, and compare a
   device's `lastSync` only with its own: clocks of two machines disagree.
5. **Uncommitted is normal, and may be the only copy.** `ccfleet capture`
   leaves records in the working tree of the data repo until the next sync,
   and their transcripts can be gone by then. Never stash, reset, clean or
   check out over a device's own folder. Bring in the fleet's commits with
   `pull_fleet`, never `git pull`/`rebase`/`--autostash`.
6. **A version tag is a release to everyone.** Every installation adopts it within
   about a day, unattended. Do not tag, and do not push to `main`, unless the
   maintainer asked for it. See [Releasing](#releasing).
7. **`status --json`, `devices --json` and exit codes are an interface.** Agents
   and scripts read them, as [docs/agents.md](docs/agents.md) and the skill
   describe. Add fields; do not rename or remove them. Keep stdout pure JSON and
   send notes to stderr. Whatever setup asks must also work without a terminal.

## Editions

`full` and `lite` are one file and one release. `edition(cfg)` is the only place
that decides; the automatic choice must use facts a cron job sees too, or a
device flips between runs. Lite is a sparse checkout (`fit_checkout`), so code
that lists `devices/` sees only its own folders there. Anything needed to collect
or sync must run without ccusage and without other devices' files. Commands that
read reports go through `require_full`.

## Model pricing interpretation

`mythosFablePricing` is an opt-in reporting rule. Preserve suffixes when
aliasing `claude-mythos-*` to `claude-fable-*` through ccusage's native alias
environment. Never change transcript or mirror model names. The wrapper may
copy published rate fields into native pricing overrides, but all token cost
calculations still belong to ccusage. Keep future-model and offline-cache
tests, preserve user config precedence, and leave missing prices visible.

## Mirror format (SCHEMA_VERSION 3, ccfleet 1.8.0)

- **Claude:** one record per `(message.id, requestId)`. Claude Code logs a
  response once per streamed block. ccusage counts the earliest record with
  the most `output_tokens`, so `collapse_claude` keeps that one. Records
  missing either id are never merged.
- **Codex:** keeps session/model context, parent lineage, token counts,
  `token_usage_record` billing fields, `compacted.compaction_response_id`, and
  `thread_settings_applied.thread_settings.service_tier`. Never retain compacted
  text or replacement history. ccusage 20.0.48 needs matched compaction usage
  and speed tiers; removing them undercounts costs. Unknown tiers clear a prior
  tier and must survive filtering. Numeric token fields use a strict allowlist.
- **Codex speed tier:** only what a session recorded is mirrored. ccusage falls
  back to the `config.toml` in a `CODEX_HOME` for usage without a tier; the mirrors
  have no such file, so that usage counts as standard. `doctor` leaves the file out
  of its comparison for the same reason.
- **ZCode:** `zcode/usage.jsonl` has one line per completed `model_usage` row,
  sorted by start time and id, merged by row id. Zero counts are left out.
  `provider_id` changes the price, and absent is not the same as unknown. The
  file exists, possibly empty, once a device's database has been read;
  `unmirrored_zcode` depends on that. ccusage needs a database, so
  `zcode_report_home` builds one in `~/.cache/ccfleet/zcode/<device>`, tagged
  with the mirror's hash and replaced atomically.
- Opening a WAL database with `mode=ro` creates `-wal` and `-shm` files next to
  it, and `immutable=1` misses rows still in the log. `read_zcode` picks by what
  is there; do not simplify it to one of them.
- A ZCode problem never fails a sync. It is printed, and what is archived stays.
- Changed or schema-old sources are re-read and merged with retained records.
  `.jsonl.zst` sources share a mirror filename with their plain counterpart.
  Never delete mirrors during `--rebuild`; vanished sources must survive.
- `codexBillingFiles` and `codexLegacyFiles` track recovered versus unrecoverable
  source coverage. Do not call a schema-only compaction a complete backfill.
- A response can span syncs. Re-reads must converge after state loss, rotation,
  compression and schema migration. State advances only after an atomic write.
- `meta.json` `schemaVersion` < 3 triggers in-place normalization; per-file state
  schema triggers the billing-field backfill from original sources.
- Snapshot outputs are exclusive, read-only creations with a canonical content
  hash. Never silently overwrite, reprice or bless an altered snapshot. Capture
  provenance while holding the sync lock and verify sources before and after.

**Fields that look removable but are not.** Each was tested; dropping it
changes ccusage output:

- `usage.iterations`, `usage.cache_creation`: priced, even when they repeat
  top-level counts.
- non-`standard` `usage.speed`: fast mode is priced differently.
- top-level `isSidechain`: ccusage 20.0.48 uses it to de-duplicate sub-agent
  records that have no requestId. 20.0.20 did not, so "it passed before" is
  not proof.
- Codex `total_token_usage` next to `last_token_usage`.
- Mirrors must use compact JSON separators: ccusage pre-filters lines on the
  literal `"usage":`.

## Collecting: sync, capture and health

- `sync_device` mirrors and saves state before anything that uses a network.
  Keep it that way: transcripts disappear, commits and pushes can be retried.
- Nothing about one source may raise out of `mirror_tree`. `mirror_file` raises,
  `mirror_source` turns that into an entry in `held` ({path: reason}), and the
  run ends with `IncompleteSync` after everything else is pushed. A vanished
  source is not a fault. State advances only for sources read completely.
- A capture rereads a growing transcript whole. That was measured: over real
  activity it is 26 MB per capture at the median and 300 MB at p99, at about
  500 MB/s, which is less than the interpreter's start-up costs over a day. An
  append-only read would have to prove that the earlier part is unchanged.
- `capture` must stay free of git, network and ccusage, and never waits for the
  sync lock. Everything that runs git in the data repo holds that lock.
- Timers have a minimal PATH. Look tools up the way `which_gh` and `which_zstd`
  do; a missing `zstd` under cron used to end whole syncs.
- `sync_health()` is what a UI should show. `health.json` is written under the
  sync lock, first when a run starts, so that a killed run shows.
- `adopt_capture` runs at the start of every sync and edits this account's
  scheduler. It must only touch a schedule that names this very file, and must
  do nothing the second time.
- Tests must never reach the real `crontab`, `launchctl` or `systemctl`. A
  temporary HOME does not protect the crontab: put fakes first on PATH, as
  `tests/test_capture.py` does.

## Verifying a format change

Unit tests cannot tell you what ccusage counts; only ccusage can. Before
changing a stripper or collapse rule, compare reports on a copy of real data: the
`devices/` folder of your own data repo. Work in scratch space, never in the clone
that syncs, and never add any of it to this repo.

1. Copy `devices/` twice, as `orig` and `new`.
2. Run the new `compact_mirror` over every folder of `new`. Import `ccfleet`
   with `importlib.machinery.SourceFileLoader`, since it has no `.py`
   extension.
3. For each copy, run ccusage the way `fleet_env` does:
   `HOME=<empty dir> TZ=UTC CLAUDE_CONFIG_DIR=<dev>/claude,... CODEX_HOME=<dev>/codex,...`.
   Run `ccusage {claude daily -b -i, claude session, claude blocks, claude monthly -b, codex daily, codex session, codex monthly, daily -b} --json --offline -z UTC`.
4. The JSON must be identical, apart from `projection` and
   `remainingMinutes` in blocks, which depend on the current time.
5. Run `compact_mirror` again: it must rewrite 0 files.
6. Repeat with the oldest supported ccusage, 20.0.48, and the newest one.

If you have no data of your own, say in the pull request that this was not done.

The live Claude Code session keeps appending to its transcript while you test.
Freeze a copy of `~/.claude/projects` before comparing live data against a
mirror, or today's numbers will differ for no real reason.

## Developing

- Keep browsing caches bounded and on demand. Never cache a report across
  changed billing inputs, engine, config or prices; do not cache errors, live
  blocks or snapshots. Native JSON stays unchanged. TUI caches are limited to
  the current minute, with **R** clearing both report and pull reuse.
- POSIX graph viewers wait for input or `SIGWINCH`; do not restore periodic
  resize polling or leave graph closures alive at the idle home screen. PTY
  tests without a foreground process group must deliver `SIGWINCH` themselves.
- The dashboard section draws from plain rows (`Dashboard`, no terminal or fleet
  needed) through `Painter`, which sends only what changed. Give every `layer` a
  key that covers all it depends on, or a stale picture stays on screen. Keep both
  outputs working: pixels, and block characters when `painter.pixels` is false.
  Only the loader thread runs reports; only the main thread writes to the screen.
- Model colours depend on the model name alone (`BRANDS`, `MODEL_LINES`). Brand
  values come from published logo sets; do not reorder or recolour by rank.
- Python 3.9 is the floor (macOS command line tools): no `match` and no
  `X | Y` types.
- Change `HELP`, the page in `docs/` and, for JSON, the skill together with the
  command they describe. `llms.txt` lists the pages.

### Tests

```sh
HOME=$(mktemp -d) python3 tests/run.py             # everything, in parallel
HOME=$(mktemp -d) python3 tests/run.py dashboard   # files whose name contains it
```

`python3 -m unittest discover -s tests` works too, only slower. Tests that compare
with ccusage or read compressed sessions are skipped without `ccusage` or `zstd`,
so install both before you change anything about the mirrors. CI runs them on Linux
and macOS with the oldest and newest supported Python, installs from scratch in
containers, and runs a smoke test on Windows.

PTY tests must drain terminal output while waiting for exit: macOS `TCSADRAIN` can
otherwise block. Compare restored terminal settings with the kernel-managed
`PENDIN` bit masked out.

## Releasing

Installed copies only ever get what a tag publishes. `install.sh` is different: the
install line reads it from `main`, so a change to it is live for new users as soon as
it is merged. It must work with the latest release.

1. Raise `__version__` in `ccfleet`.
2. Add `## [X.Y.Z] - YYYY-MM-DD` to [CHANGELOG.md](CHANGELOG.md). Its text becomes
   the release notes.
3. Check what will be published: `python3 tests/release.py vX.Y.Z dist`. It refuses
   a tag that does not match the code, or a version without a changelog entry.
4. When it is merged and CI is green on `main`, the maintainer tags that commit
   `vX.Y.Z` and pushes the tag.

`.github/workflows/release.yml` then runs the tests and publishes a GitHub release
with `ccfleet`, `install.sh` and `release.json`, which holds the version and the
sha256 of `ccfleet`.

Installations look at `releases/latest/download/release.json` during a sync, once a
day (`maybe_public_update`). If the version is higher than theirs, they download the
file of that version, compare the checksum and replace themselves (`adopt_tool`).
So:

- An installation never goes back to a lower version. Repair a bad release with a
  higher one.
- The updater of the *previous* version installs the new one. Keep the
  `__version__ = "X.Y.Z"` line, the top-level functions `main`, `cmd_sync` and
  `cmd_report`, both fields of `release.json` and a size below 8 MiB, or old copies
  will refuse the update.
- The machines of one fleet update at different times. The new version and the one
  before it must be able to work on the same data repo.
- A failed update must never stop a sync.

`ccfleet release` is something else. It puts this copy into the user's *own* data
repo, and only their machines adopt it (`maybe_self_update`, tried before the public
release). It is for trying a build on your own fleet. Give such a build a version
below the next public one, or your machines will not take that release.
