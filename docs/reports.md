# Reports

## Tables

```sh
ccfleet daily
ccfleet weekly
ccfleet monthly -b       # every model and token kind
ccfleet session
ccfleet blocks           # Claude's 5-hour billing windows
ccfleet blocks --live    # the current one, refreshed every 5 seconds
```

These cover every machine and every agent. For one agent:

```sh
ccfleet claude daily
ccfleet codex daily
ccfleet zcode daily
```

ccfleet passes other options on to ccusage, so its filters work too:

```sh
ccfleet daily --since 2026-12-01 --until 2026-12-31
ccfleet daily --last 7
ccfleet daily -z UTC
```

`ccfleet daily --help` shows ccusage's own list of options.

Reports pull the other machines' data first. `--no-pull` skips that. `--offline` makes
no request for prices or exchange rates and uses the prices built into ccusage, which
may not know the newest models.

In a colour terminal a report is drawn across the window. In a pipe, or in a terminal
that does not report its colours, you get a bordered table with exact counts.
`ccfleet` without a command prints the daily report when its output is redirected.

## JSON

```sh
ccfleet daily --json
```

This is ccusage's own format, unchanged, and always in US dollars. It works for every
table above. `ccfleet status --json` and `ccfleet devices --json` describe the fleet
instead of the usage.

## Graphs

```sh
ccfleet graph                    # the last 14 days
ccfleet graph --last 30
ccfleet graph weekly --tokens
ccfleet graph monthly --since 2026-01-01 --until 2026-12-31
ccfleet graph lifetime           # cumulative, from the first recorded day to now
```

The graph uses the same numbers as the tables. Its total cost and tokens are printed
below it.

- The default is the last 14 periods. **Graph periods** in Settings changes that. If
  there was no usage in that time, the graph shows the latest periods that have some,
  and says so.
- Periods without usage are drawn as zero.
- `lifetime` always covers everything, so it does not accept dates. The line joins
  daily totals. It stays flat on days without usage.
- `--tokens` plots tokens, and `--cost` cost if you made tokens the default. The cost below a
  token graph is in US dollars; `--no-cost` hides it.
- The graph fits the window. In a very small one you get only the totals.

In the dashboard, the Lifetime view has this chart for all models or for one, and `c`
makes the Daily, Weekly and Monthly charts cumulative.

## Currency

A new installation shows costs in the currency of your region if ccfleet can get a
rate for it, and otherwise in US dollars. Change it with `$` in the dashboard, in
Settings, or for one report:

```sh
ccfleet daily --currency EUR
ccfleet daily --currency EUR --exchange-rate 0.90
ccfleet daily --currency USD
```

Any three-letter code with a published rate works. Rates come from
[Frankfurter](https://frankfurter.dev/), once a day, and the report states the rate and
its date. Only the currency pair is sent. A manual rate is the number of units you get
for 1 US dollar; it is dropped when you switch to another currency. Amounts have the usual
number of decimals, so none for yen.

One rate is applied to the whole report. It is not the historical rate of each day.
Offline, the last saved rate is used. If there is none, the report stops and says so
instead of showing dollars as something else. Stored usage and JSON stay in US dollars.
`--no-cost` hides costs.

## Freeze a report

Live reports change when prices, rates or data change. A snapshot does not:

```sh
ccfleet sync
ccfleet snapshot codex daily --since 2026-12-01
ccfleet snapshot --output ~/usage-report.json daily
ccfleet snapshot verify ~/usage-report.json
```

A snapshot holds the report as JSON, plus what it was made from: the commit of your data
repo, a hash of every source file, the options, the ccusage version, the pricing mode,
the exchange rate and any warnings about incomplete data. The file is read-only and is
never overwritten. Without `--output` it goes to `~/.local/state/ccfleet/reports/`.

`verify` checks that the file has not changed. It does not fetch prices or count again.
The hash shows an alteration, but it is not a signature: someone who can replace the
report can replace the hash as well.

Taking a snapshot commits what this machine has captured so far, and pushes it unless
you turned pushing off. It works for `daily`, `weekly`, `monthly` and `session`, and
stops if data changes while it runs. The snapshot itself stays on this machine unless
you share it.
