# Privacy

ccfleet has no server and no account. Your usage data goes into a private GitHub repo in
your own account. Setup refuses a repo that is public.

## What is copied to your repo

| Source | Fields |
|---|---|
| Claude Code | time, model, token and cache counts, web search counts, speed and service tier, message, request and session ids, whether it was a sub-agent, project folder name |
| Codex | time, model, token counts, speed tier, session, parent-session, turn and response ids, which Codex program it was and its version, model provider |
| ZCode | time, provider, model, token counts, request and session ids |
| Codex account, if Codex is signed in | tokens per day, lifetime and peak tokens, streaks, longest turn, a hash of email and workspace |
| The device | its name (the host name, unless you choose another), a hash that tells two machines apart, operating system, versions of ccfleet and ccusage, edition, time of the last sync |
| [Other accounts](shared-machines.md), if you turn that on | the same, and the account name |

The commits are made in the name of `ccfleet`, not with the name and email address of your git
configuration.

Session files keep their names, which are ids and, for Codex, the date.

## What is never copied

Prompts, replies, thinking, tool calls and their output, code, file contents, the working
directory, git branches, session titles, credentials and your account's email address.

For Claude Code, everything outside the token counts is dropped unless it is on a short
list. Inside the token counts, unknown fields are kept if they are numbers or a short word, so
that a new kind of token is not missed. Anything that could be a sentence is dropped or hashed. For Codex and ZCode, only listed fields are kept. The rules are in
`strip_claude_record`, `strip_codex_record` and `strip_zcode_row` in the
[source](../ccfleet).

See for yourself what a sync will share, without sharing it:

```sh
ccfleet sync --no-push
git -C ~/.local/share/ccfleet/data show --stat
```

## Project names

Claude Code names a project's folder after its path, such as `-home-you-work-shop`, and
that name is copied. It can show your user name and what you work on. To store a code
instead, say so when you install, before the first sync:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --hash-projects
```

On a machine that already syncs, the setting is **Hash project/account names** in Settings.
It applies from the next sync. Names that were pushed before stay in the repo and its
history. The setting also hashes the names of other accounts.

## Who is contacted

| Server | When | What it learns |
|---|---|---|
| GitHub, your data repo | every sync, and before reports | the data above |
| GitHub, ccfleet's releases | once a day during a sync, unless updates are off | that a ccfleet is asking, and its version |
| npm | once a day during a sync on full devices, unless ccusage updates are off; and when setup installs ccusage | a request for ccusage |
| Frankfurter | once a day, if you use another currency than US dollars | the currency |
| GitHub, once during setup without its CLI | to check that your repo is not public | the name of the repo |
| OpenAI | every sync, if Codex is signed in; through your own Codex program | that you read your own usage |
| ccusage's price source, LiteLLM's list on GitHub | when you open a report, unless `--offline` | a request for the list |

ccfleet itself sends no telemetry. `ccfleet demo` contacts nobody, except for an exchange
rate if you add `--currency`.

The npm builds of ccusage, which are also the ones ccfleet downloads, normally report once a day
that they are in use. ccfleet turns that off for the reports it runs, by setting
`CCUSAGE_TELEMETRY_DISABLED=1`. Set it to `0` yourself to allow it.
[What ccusage sends](https://ccusage.com/guide/telemetry)

## Deleting data

`ccfleet uninstall --purge` removes everything from one machine. To delete the shared data,
delete the repo on GitHub, and run that command on every machine so that none of them has a
copy left.
