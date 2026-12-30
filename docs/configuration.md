# Configuration

Use `ccfleet settings`, or `s` in the dashboard. `ccfleet config` prints the settings in
effect. They are stored in `~/.config/ccfleet/config.json`, and each machine has its own.

## Settings

| In Settings | In the file | Default | |
|---|---|---|---|
| Device name | `deviceName` | host name | shown on every machine after the next sync; the folder in the data repo keeps its first name, `deviceId` |
| Display currency | `currency` | your region's | [Currency](reports.md#currency) |
| Exchange rate | `exchangeRate` | `null` | `null` is automatic; a number is units per US dollar |
| Sync schedule | `syncMinutes` | set by setup | `0` is manual |
| Daily sync time | `syncTime` | `"00:00"` | local time, for a daily sync |
| Push after syncing | `autoPush` | `true` | off: commits stay on this machine |
| Pull before reports | `autoPull` | `true` | off: like `--no-pull` |
| Automatic ccfleet updates | `autoUpdate` | `true` | [Updating](updating.md) |
| Automatic ccusage updates | `autoUpdateCcusage` | `null` | `null` follows `fleet.json` in the data repo |
| Default report period | `reportPeriod` | `"daily"` | the first view, and the period of `ccfleet graph`; also `"weekly"`, `"monthly"`, `"lifetime"` |
| Report timezone | `reportTimezone` | `""` | a name such as `"Europe/London"`; empty is the system's |
| Graph metric | `graphMetric` | `"cost"` | or `"tokens"` |
| Graph periods | `graphPeriods` | `14` | 1 to 366 |
| Terminal color | `color` | `true` | |
| Hash project/account names | `hashProjectNames` | `false` | [Project names](privacy.md#project-names) |
| Collect other accounts | `collectOtherUsers` | `false` | [Shared machines](shared-machines.md) |
| Accounts to collect | `otherUsers` | `[]` | empty is every eligible account |
| Claude source folders | `claudeDirs` | `["~/.claude"]` | |
| Codex source folder | `codexDir` | `"~/.codex"` | |
| ZCode source folder | `zcodeDir` | `"~/.zcode"` | several folders separated by commas |
| Sync Codex account usage | `syncCodexAnalytics` | `true` | [Codex account history](codex-account.md) |

These are only in the file:

| Key | Default | |
|---|---|---|
| `captureMinutes` | `5` | set with `ccfleet autosync hourly --capture 15`; `0` is off |
| `edition` | automatic | set with `ccfleet edition` |
| `repo`, `deviceId`, `dataDir` | set by setup | |
| `fleetUpdates` | `false` in a new setup | also accept a ccfleet from [your own data repo](updating.md#run-your-own-build) |
| `codexAnalyticsAccountKey` | `null` | [a label for your Codex account](codex-account.md#several-codex-accounts) |
| `freeModels`, `mythosFablePricing` | off | [Prices you can change](accuracy.md#prices-you-can-change) |

Changing the schedule in the file does not change the timers. Use Settings or
`ccfleet autosync`.

New source folders and privacy settings apply from the next sync. Run
`ccfleet sync --rebuild` to read all files in the new folders again.

If your agents use other folders, set them here and not only in your shell, because timers
do not see your shell's variables. `ZCODE_HOME` is used as the default for `zcodeDir`.

## Environment variables

| Variable | |
|---|---|
| `NO_COLOR` | no colours |
| `CCFLEET_CCUSAGE` | the ccusage program to use; it is then never updated by ccfleet |
| `CCFLEET_RELEASES_URL` | another place to get releases from, for example a mirror |
| `CCUSAGE_TELEMETRY_DISABLED` | `1` unless you set it to `0`: [ccusage's telemetry](privacy.md#who-is-contacted) is off |

## Files

| Path | |
|---|---|
| `~/.local/bin/ccfleet` | the program |
| `~/.config/ccfleet/config.json` | the settings |
| `~/.local/share/ccfleet/data` | your clone of the data repo; may hold usage that is nowhere else |
| `~/.local/state/ccfleet/` | logs, sync state, saved reports, Codex account history, ccfleet's own ccusage |
| `~/.cache/ccfleet/` | exchange rates and other things that can be fetched or built again |

In the data repo:

| Path | |
|---|---|
| `devices/<device>/claude`, `codex`, `zcode` | usage records, in the folder layout of the agents |
| `devices/<device>/codex-analytics/` | Codex account history |
| `devices/<device>/meta.json` | name, system, versions and time of the last sync |
| `devices/<device>/removed.json` | which other devices this one took off the list, or put back |
| `fleet.json` | settings for the whole fleet; `autoUpdateCcusage` is `true` in a new one |
