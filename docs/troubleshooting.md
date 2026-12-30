# Troubleshooting

Start with these two. They say what is wrong in most cases:

```sh
ccfleet status
ccfleet doctor
```

## Installing

**`ccfleet: command not found`.** `~/.local/bin` is not on your PATH. Add this to your shell
configuration, or run `~/.local/bin/ccfleet`:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

**`cannot reach …`** or **`not logged in to GitHub`.** Nothing was changed. Run `gh auth login`,
then the same line again. To use ccfleet without GitHub, add `--local`.

**`… is public`.** ccfleet does not put usage data in a public repo. Make it private on GitHub
or choose another one.

**The download does not match its checksum.** Nothing was installed. Try again; if it stays,
[open an issue](https://github.com/scotej/ccfleet/issues).

## Syncing

**`holds something else, not ccfleet data`.** The repo you named has other files in it. Choose
another name and setup creates the repo.

**A push is refused.** `ccfleet status` shows git's reason. Usually the login has expired: run
`gh auth login` and `gh auth setup-git`, then `ccfleet sync`.

**It works by hand but not on the timer.** Timers have no SSH agent and cannot answer questions.
Use an `https://` remote with the GitHub CLI's login. On Linux, run the timer's job yourself and
read its output:

```sh
systemctl --user start ccfleet-sync.service
journalctl --user -u ccfleet-sync -n 20
```

On other systems, look in `~/.local/state/ccfleet/ccfleet.log`.

**Nothing syncs on a Linux server while nobody is logged in.** Run `loginctl enable-linger`.

**`… could not be fully read and will be tried again`.** Everything else was synced. The message
names one of the files and the reason. A damaged line is usually left by an agent that crashed;
its other records are saved. Delete or repair the file, or leave it.

**`Compressed Codex history needs Python 3.14+ or the zstd command`.** Install `zstd` and sync
again. Nothing was lost.

**`Commits here and in the fleet both change …`.** Someone edited a shared file in the data repo
on two machines. Resolve it with git in `~/.local/share/ccfleet/data`. That folder can hold usage
that is not committed yet, so do not run `git stash`, `git clean` or `git checkout .` there.

## Reports

**`this device runs the lite edition`.** Lite has no reports. Use another machine, or
`ccfleet edition full`.

**`ccusage … predates required accounting fixes`.** Update ccusage, for example with
`npm i -g ccusage`.

**The total is lower than expected.** Look at Devices in the dashboard. A machine marked `▲` has
not synced for 20 days. A report also says when a model has no known price; its cost is then
missing. [Accuracy](accuracy.md#what-can-be-missing) lists the other reasons.

**The numbers differ from `ccusage` on the same machine.** ccfleet counts all machines, and
sessions that are already deleted here. `ccfleet doctor` compares like with like. For Codex, see
[fast mode](accuracy.md#codex).

**`Incomplete source history: …`.** Some Codex sessions in the data repo were copied by an old
ccfleet that left out fields that affect the price. Run `ccfleet sync` on the device it names.
Sessions whose original is gone stay as they are, and the warning stays with them.

**Costs are in US dollars although you chose another currency.** There was no exchange rate. Go
online once, or set a rate in Settings.

**No pixels, only blocks.** Your terminal does not support the Kitty graphics protocol, or you
are in tmux. Everything else works the same.

## Still stuck?

[Open an issue](https://github.com/scotej/ccfleet/issues) with the output of `ccfleet version` and
the message. Check first that it shows no project or host names you want to keep to yourself.
