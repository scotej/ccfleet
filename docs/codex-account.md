# Codex account history

The Codex app shows token totals for your whole account on its
[Profile page](https://learn.chatgpt.com/docs/reference/settings#profile), and the CLI
shows them under `/usage`. ccfleet can save that history and share it between your
machines.

It is a separate report. Codex gives one number per day, without models, token kinds or
session ids. It therefore cannot be priced or matched to sessions, and ccfleet never
adds it to the tables and graphs.

## See it

```sh
ccfleet analytics
ccfleet analytics weekly --since 2026-09-01 --until 2026-09-30
ccfleet analytics monthly
ccfleet analytics lifetime
ccfleet analytics daily --json
```

In the dashboard, press `a`.

- Days are the ones Codex reports. Codex does not say which timezone they are in, or
  whether the history is complete. Weeks start on Monday.
- `lifetime` shows all saved days and, separately, the lifetime total that Codex gives.
  The two can differ and are never added up. It does not accept dates.

## Fetch it

Every `ccfleet sync` does this if the Codex CLI is installed and signed in with a ChatGPT
account. A login with only an API key, or through Bedrock, has no such history. To do it
now:

```sh
ccfleet analytics fetch
ccfleet sync                 # shares it with your other machines
```

ccfleet starts the Codex app server on your machine and asks it for
[your account's usage](https://learn.chatgpt.com/docs/app-server#7-token-usage-chatgpt). It
does not start a conversation with a model. If this fails during a sync, what was saved
stays and the sync goes on. `fetch` shows the reason. It waits 45 seconds for an answer;
`--timeout SECONDS` changes that.

Only your own login is used, also when other accounts on the machine are collected. A
machine without Codex can show what the others shared.

To turn it off on a machine, switch off **Sync Codex account usage** in Settings. What was
already shared stays in the data repo.

## Several Codex accounts

```sh
ccfleet analytics list
ccfleet analytics daily --account-key KEY_FROM_THE_LIST
```

The key is a hash of your email and workspace, so the same account has the same key on
every machine. If Codex does not say which account it is, choose a label yourself and use
the same one on every machine:

```sh
ccfleet analytics fetch --account-key my-personal-workspace
```

The label is hashed too. To use it for every sync, set `codexAnalyticsAccountKey` in the
[configuration](configuration.md).

## Move it by hand

```sh
ccfleet analytics fetch --export ~/codex-analytics.json
ccfleet analytics import ~/codex-analytics.json
```

`--export` also works with a saved report, without fetching. An export always holds the full
history, whatever dates the report shows.

## Why repeated fetches do not add up

For each day and each total, the newest observation replaces the older one. Nothing is
summed. A day that Codex stops returning stays saved, and an old export cannot overwrite a
newer number.
