# Accuracy

## Who counts

[ccusage](https://github.com/ccusage/ccusage) does. ccfleet copies the fields ccusage
reads and runs it over the copies of all machines at once. ccfleet has no price list and
adds up no tokens itself, so the numbers follow ccusage when its prices change.

Costs are estimates at API prices. They are not your subscription bill.

## Check it yourself

```sh
ccfleet doctor
```

It runs ccusage twice, over the sessions still on this machine and over their copies, and
compares every day. It ends with `verdict: PASS` or `FAIL`. Sessions that changed since the
last sync, and copies whose original is gone, cannot be compared, so it counts them
separately. For ZCode it compares the requests that ZCode still has.

If ccusage ever starts to read something that ccfleet does not copy, this is where it shows.

## What is counted once

ccusage recognises a request by its message and request id. A session that reaches the repo
from two machines is counted once. So is an account that was collected on a shared machine
and later runs ccfleet itself.

## What can be missing

- **Sessions deleted before ccfleet saw them.** Captures every 5 minutes keep this small,
  but usage from before the installation that the agent has already deleted is gone. A
  [backup](syncing.md#sessions-that-were-deleted) can bring it back.
- **Machines that have not synced.** The Devices view marks them after 20 days.
- **Prices.** For a model without a known price, tokens are counted and the cost is left out.
  The report names the model.
- **Other agents on other machines.** Only Claude Code, Codex and ZCode are copied. ccusage
  knows more agents, and finds their data on the machine you run the report on. So
  `ccfleet daily` includes this machine's own usage of them, but not that of the others.
  `ccfleet claude daily`, `codex daily` and `zcode daily` hold fleet data only.

## ccusage version

Reports, `doctor` and snapshots need ccusage 20.0.48 or newer and refuse an older one.
Earlier versions miss some records and price some models differently. The tests of ccfleet
use 20.1.6.

## Codex

Active and archived sessions are read, including the compressed ones (`.jsonl.zst`), which
need Python 3.14 or the `zstd` command.

**Fast mode** costs more, and ccusage prices it that way. Newer Codex versions record the
speed of each session, and ccfleet copies it. Usage without a recorded speed is priced as
standard. ccusage on its own would use the current setting in Codex's `config.toml` for such
usage, so its number can be higher if you have fast mode on there. ccfleet does not read that
file, because today's setting says nothing about an old session.

Codex's own account totals are a [separate report](codex-account.md).

## ZCode

ZCode keeps usage in a database, `~/.zcode/cli/db/db.sqlite`. ccfleet only reads it, also
while ZCode is running, and copies the completed requests. If you delete a session in ZCode,
its usage is gone there but stays in your data repo. If the database is locked or has an
unknown layout, the sync says so, keeps what it has and tries again next time.

Session reports show no folder for ZCode, because ccfleet does not copy it.

ccusage reads a database and not text, so ccfleet builds one for each device from the copies,
in `~/.cache/ccfleet/zcode/`. It can be deleted at any time.

## Prices you can change

These are options in `~/.config/ccfleet/config.json`. They affect the reports on this machine
only and change nothing that is stored.

- `"freeModels": ["vendor/some-model"]`: these models cost nothing. Use the exact names. Their
  tokens are still counted.
- `"mythosFablePricing": true`: price each `claude-mythos-…` model like the `claude-fable-…`
  model with the same ending. This is an assumption, so it is off by default, and a report that
  uses it says so. ccfleet gets the Fable prices once a day from the LiteLLM list that ccusage
  uses, and keeps them for offline use. Tables show the Mythos name; JSON shows the Fable name.
  If a report contains both models, they share one line with both names. If there is no matching
  price, the model is reported as having none.

Price overrides in your own ccusage configuration take precedence over both.

## How the copies stay exact

- Claude Code writes a response several times while it streams. ccusage counts the earliest
  record with the most output tokens, and the copy keeps that one.
- From Claude's token counts, only what cannot change a price is left out: the inference
  region, `standard` as speed or service tier, web search counts that are all zero, and the
  thinking tokens that are already part of the output tokens.
- A changed file is read again as a whole and merged with the copy. Reading the same session
  twice, or losing ccfleet's state files, does not count anything twice.
- A line that is still being written waits for the next run. A damaged line is reported, and
  the lines around it are kept.
- Copies are replaced in one step, so an interrupted run leaves the old one or the new one. A
  copy that is itself damaged is not published. Restore it from git with
  `git checkout -- FILE` in the data repo.

[AGENTS.md](../AGENTS.md) describes the format and how to test a change to it.
