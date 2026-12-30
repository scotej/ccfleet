# Changelog

All notable changes to ccfleet are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Installed copies look for a new release once a day and update themselves.

## [Unreleased]

## [1.12.0] - 2026-12-30

### Added

- Retired devices can be taken off the list, from any machine: `ccfleet devices remove NAME`, or
  `d` in the dashboard's Devices view. What they used still counts in every total. A device that
  syncs again is back by itself; `ccfleet devices restore NAME` does it by hand.

### Changed

- The ▲ mark appears after 20 days without a sync instead of 7.

### Fixed

- Resizing the terminal now always redraws the dashboard and graphs. Rarely, a resize was missed
  until the next key press.

## [1.11.1] - 2026-12-30

### Fixed

- `ccfleet doctor` no longer reports a mismatch when an agent writes to its session while the
  check runs. Such a session is left out and counted as changed since the last sync.

## [1.11.0] - 2026-12-30

The first public release. ccfleet shows what your coding agents used and cost, on all your
machines together. Earlier versions were not published.

### Added

- **Dashboard.** `ccfleet` fills the terminal window with daily, weekly, monthly, session,
  5-hour block and device views. Terminals with the Kitty graphics protocol draw it in
  pixels, others in block characters. `ccfleet demo` shows it with made-up data.
- **Claude Code, Codex and ZCode** in one total. ccusage counts and prices them. Codex usage
  in fast mode is priced as such where Codex recorded it.
- **One fleet from many machines.** Each machine copies only its billing fields into a private
  GitHub repo that you own. `ccfleet invite` prints the line that adds the next machine.
  `--local` works on one computer without GitHub.
- **Install line and setup.** The installer checks the download against its checksum.
  `ccfleet setup --yes` takes its answers from flags, for scripts and coding agents.
- **Full and lite.** Servers without a desktop get lite, which only collects and syncs.
- **Deleted sessions still count.** Between syncs, a capture every 5 minutes copies new records
  on the machine itself. `ccfleet capture --from DIR` adds sessions from a backup.
- **Reports, graphs and JSON.** `daily`, `weekly`, `monthly`, `session`, `blocks` and `graph`
  cover every machine. `--json` works on the reports, `status` and `devices`. Tables and the
  dashboard can use another currency than US dollars.
- **Checks.** `ccfleet status` lists what needs attention. `ccfleet doctor` compares the copied
  records with the originals. `ccfleet snapshot` saves a report that can be verified later.
- **Other accounts** on a shared machine can be counted too, if you turn that on.
- **Codex account history**, the token totals from Codex's own Profile page, as a separate report.
- **Updates and removal.** ccfleet updates itself from GitHub releases, which can be turned off.
  `ccfleet update` looks at once, and `ccfleet uninstall` removes it and keeps your data.
- **For coding agents:** a [setup guide](https://github.com/scotej/ccfleet/blob/main/docs/agents.md),
  a [skill](https://github.com/scotej/ccfleet/blob/main/skills/ccfleet/SKILL.md) for usage
  questions, and `llms.txt`.

[Unreleased]: https://github.com/scotej/ccfleet/compare/v1.12.0...HEAD
[1.12.0]: https://github.com/scotej/ccfleet/compare/v1.11.1...v1.12.0
[1.11.1]: https://github.com/scotej/ccfleet/compare/v1.11.0...v1.11.1
[1.11.0]: https://github.com/scotej/ccfleet/releases/tag/v1.11.0
