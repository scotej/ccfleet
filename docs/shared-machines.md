# Several accounts on one machine

A shared computer is one device in your fleet but holds several people's usage.
ccfleet can count the other accounts too. This is meant for machines you administer,
and it is off until you turn it on.

```sh
ccfleet users
```

```
account  uid   claude     codex    zcode   status
-------  ----  ---------  -------  ------  ----------------------------
alice    1001  412 files  8 files  1 file  eligible
bob      1002  1 file     -        -       reports itself
carol    1003  12 files   -        -       opted out (~/.ccfleet-optout)
dave     1004  ?          ?        ?       no read access

collecting: off -- `ccfleet users on` counts the eligible account(s) above
```

The list only looks at folder and file names. No transcript of another account is opened
before you turn it on:

```sh
ccfleet users on
ccfleet users off
```

Setup asks the same question when there are accounts to count. To count only some of
them, choose them in Settings under **Accounts to collect**.

Each account gets its own folder in the data repo, `devices/<device>.<account>`, and its
own line, marked `+`, in `ccfleet devices`. All reports include it. Only
[the same billing fields](privacy.md) are copied as for your own account, plus the account
name. `ccfleet doctor` checks each account's copy against that account's own files.

## Which accounts are skipped

- one that runs ccfleet itself, because it reports its own usage
- one that has a file called `~/.ccfleet-optout`
- one whose home folder this account may not read
- one whose `.claude`, `.codex` or `.zcode` belongs to someone else
- one that is not in `otherUsers`, if you filled that in

Only plain files are opened, so a named pipe in someone's folder cannot hold up the sync.

If an account starts to run ccfleet itself later, it is no longer collected here. What both
have is counted once.

## Homes you may not read

On most systems other people's home folders are closed. Collecting them then takes root:

```sh
sudo ~/.local/bin/ccfleet users on
sudo ~/.local/bin/ccfleet sync
ccfleet autosync hourly
```

Under sudo, ccfleet still uses your settings, your data repo and your git login, and gives
the files it writes back to you. Run `autosync` without sudo. If it needs root, the timer
runs `sudo -n`, which works only if your sudo rules allow that command without a password.

Whatever could not be read is reported, because the account's numbers are then incomplete.
