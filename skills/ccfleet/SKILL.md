---
name: ccfleet
description: Answer questions about the user's own coding-agent usage and cost (Claude Code, Codex, ZCode) across all their machines with the ccfleet command. Use for questions such as "how much did I spend this week and on which model", "what did yesterday cost", "which session or project was the most expensive", "how much is left of my 5-hour block", or "which machine stopped syncing".
---

# ccfleet

`ccfleet` keeps token counts from Claude Code, Codex and ZCode on every machine
of the user, and reports on all of them at once. The commands here print JSON to
stdout and notes to stderr. They need no terminal and ask nothing.

If `ccfleet` is not on `PATH`, use `~/.local/bin/ccfleet`. If that is missing
too, it is not installed; setup is described in
https://github.com/scotej/ccfleet/blob/main/docs/agents.md and needs the user's
agreement.

## Which command

| Question | Command |
|---|---|
| Today, this week, this month | `ccfleet daily --last 1 --json`, `weekly`, `monthly` |
| The last N days, weeks or months | `ccfleet daily --last 7 --json` |
| A range of dates | `ccfleet daily --since 2026-12-01 --until 2026-12-15 --json` |
| Per tool (Claude Code, Codex, ZCode) | add `--by-agent` |
| Expensive sessions | `ccfleet session --since 2026-12-01 --json` |
| Per project, Claude Code only | `ccfleet claude daily --instances --json` |
| The current 5-hour block | `ccfleet blocks --active --json` |
| Which machines report in, and when they last did | `ccfleet devices --json` |
| Is syncing healthy on this machine | `ccfleet status --json` |

## Examples

This week, by model, most expensive first:

```sh
ccfleet weekly --last 1 --json |
  jq '.weekly[0] | {week: .period, cost: .totalCost, models: ([.modelBreakdowns[] | {modelName, cost, missingPricing}] | sort_by(-.cost))}'
```

This month, by tool:

```sh
ccfleet monthly --last 1 --by-agent --json |
  jq '.monthly[0].agents[] | {agent, totalCost, totalTokens}'
```

The five most expensive sessions since a date:

```sh
ccfleet session --since 2026-12-01 --json |
  jq '.session | sort_by(-.totalCost) | .[:5][] | {agent, id: .period, last: .metadata.lastActivity, totalCost}'
```

Cost per Claude Code project since a date:

```sh
ccfleet claude daily --instances --since 2026-12-01 --json |
  jq '.projects | map_values(map(.totalCost) | add)'
```

Hours since each machine last synced. The report before it fetches the latest
data, which `devices` alone does not do:

```sh
ccfleet daily --last 1 --json > /dev/null
ccfleet devices --json |
  jq -r '.[] | [(.deviceName // .deviceId), .lastSync, ((now - (.lastSync | fromdateiso8601)) / 3600 | floor)] | @tsv'
```

What needs attention on this machine:

```sh
ccfleet status --json | jq '{configured, edition, problems: .health.problems, lastSyncOk: .health.lastSyncOk}'
```

## Shapes

`daily`, `weekly`, `monthly` and `session` have one list, named like the command,
and `totals`:

```json
{
  "weekly": [
    {
      "period": "2026-12-28",
      "agent": "all",
      "inputTokens": 143705,
      "outputTokens": 90607,
      "cacheCreationTokens": 360000,
      "cacheReadTokens": 7320000,
      "totalTokens": 7944312,
      "totalCost": 3.88616,
      "modelsUsed": ["claude-opus-5-6", "gpt-5.5"],
      "modelBreakdowns": [
        {"modelName": "claude-opus-5-6", "cost": 1.60976, "inputTokens": 7905, "outputTokens": 24907,
         "cacheCreationTokens": 120000, "cacheReadTokens": 2400000}
      ],
      "metadata": {"agents": ["claude", "codex", "zcode"]}
    }
  ],
  "totals": {"inputTokens": 143705, "outputTokens": 90607, "cacheCreationTokens": 360000,
             "cacheReadTokens": 7320000, "totalTokens": 7944312, "totalCost": 3.88616}
}
```

- `period` is a day (`2026-12-30`), the Monday a week starts on, a month
  (`2026-12`), or a session id.
- Days, weeks and months run from oldest to newest. A period without usage has
  no row, and a range without any usage has an empty list.
- In `session`, `agent` is `claude`, `codex` or `zcode`, and
  `metadata.lastActivity` is a UTC time.
- With `--by-agent`, each row has `agents`: rows of the same shape, one per tool.

Reports on one tool are different:

| Command | List | Date field | Cost field | Models |
|---|---|---|---|---|
| `ccfleet claude daily --json` | `daily` | `date` | `totalCost` | `modelBreakdowns` |
| `ccfleet claude weekly --json` | `weekly` | `week` (starts on **Sunday**) | `totalCost` | `modelBreakdowns` |
| `ccfleet claude monthly --json` | `monthly` | `month` | `totalCost` | `modelBreakdowns` |
| `ccfleet claude session --json` | `sessions` | `firstActivity`, `lastActivity` | `totalCost` | `modelBreakdowns` |
| `ccfleet claude daily --instances --json` | `projects`: an object, folder name to a list of days | `date` | `totalCost` | `modelBreakdowns` |
| `ccfleet codex daily --json` | `daily` | `date` | `costUSD` | `models`: an object, name to token counts |
| `ccfleet zcode daily --json` | `daily` | `date` | `totalCost` | `modelBreakdowns` |

`blocks` has only `blocks`. With `--active` it holds the current one, or none:

```json
{"blocks": [{"startTime": "2026-12-30T09:00:00.000Z", "endTime": "2026-12-30T14:00:00.000Z",
  "isActive": true, "isGap": false, "costUSD": 0.7897, "totalTokens": 1701100,
  "models": ["claude-opus-5-6"],
  "burnRate": {"costPerHour": 0.7897, "tokensPerMinute": 28351.67, "tokensPerMinuteForIndicator": 351.67},
  "projection": {"remainingMinutes": 202, "totalCost": 3.45, "totalTokens": 7428137}}]}
```

`devices` is a list, and `status --json` has the same one. An entry with
`account` is another account on the machine named in `collectedBy`:

```json
[{"deviceId": "home-server", "deviceName": "home-server", "thisDevice": false, "removed": false,
  "lastSync": "2026-12-18T09:00:00Z", "edition": "lite", "platform": "Linux x86_64",
  "ccfleetVersion": "1.11.0", "ccusageVersion": "20.1.7"}]
```

`status` has `configured`, `edition`, `deviceId`, `repo`, `version` and
`health`. `health.problems` is a list of sentences, empty when all is well.
`health.lastSyncOk` and `health.lastPushOk` are UTC times or `null`.

## Reading the numbers

- Costs are US dollars at API token prices, whatever currency the user's tables
  show. With a subscription, that is not what they paid. Say so if they ask
  about a bill.
- `"missingPricing": true` on a model, or a name in `totals.unpricedModels`,
  means that its tokens are counted and its cost is not. Say that the total is
  too low, and name the model.
- Days follow this machine's timezone, or the report timezone in the settings.
  Add `-z UTC` or another zone to choose.
- The totals include every machine, but only up to each one's last sync. If one
  has not synced for a while, say that its newest usage is missing.
- There is no JSON report per machine. The dashboard has one: the user runs
  `ccfleet` and presses `6`.
- `ccfleet analytics --json` is the token history of a Codex account. It covers
  the same work as the Codex reports. Never add the two.

## Which machine stopped syncing

Compare each `lastSync` with now, and leave out devices with `"removed": true`: the
user retired those. The dashboard marks a machine after 20 days. A
laptop that is switched off is quiet too, so ask before calling it broken. The
reason is only visible on that machine: there, `ccfleet status` lists problems
and `ccfleet sync` shows the error.

## Limits

- These commands only read, except that reports fetch the user's own data repo.
  Offline, add `--no-pull`.
- Do not run `setup`, `uninstall`, `autosync`, `edition`, `users` or `release`
  to answer a question. Do not edit `~/.local/share/ccfleet/data`.
- Exit 1 with `this device runs the lite edition`: this machine only reports in.
  Ask on another machine. Its `devices --json` lists only itself.
- Exit 1 with `no ccfleet data repo`: ccfleet is installed but not set up.
- Exit 2: ccusage, which makes the reports, did not accept an option. An older
  one may lack `--last`; use `--since`.
- Device names, project names and session ids are private. Leave them out of
  anything public.
