# Updating

## ccfleet

ccfleet updates itself. During a sync, at most once a day, it looks for a
[new release](https://github.com/scotej/ccfleet/releases) on GitHub. It checks the download
against the checksum of the release, makes sure that the program is complete, and then
replaces itself. The next run uses the new version. If any of this fails, nothing changes,
the sync goes on, and ccfleet tries again later.

```sh
ccfleet version     # what runs here
ccfleet update      # look now
ccfleet devices     # what runs on every machine
```

To stop automatic updates on a machine, turn off **Automatic ccfleet updates** in Settings.
`ccfleet update` still works. To install a particular release:

```sh
curl -fsSL https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh -s -- --version 1.11.0
```

On a new machine this also turns automatic updates off, so that it stays on that release. On one
that is set up already, turn them off in Settings. ccfleet never goes back to an older version by
itself.

Only an installed copy is replaced. A symbolic link, or a copy that you run from a git
checkout, is left alone.

## ccusage

If ccusage is installed, full devices ask npm once a day during a sync whether there is a new
version. If there is, ccfleet downloads the program for this system, checks npm's SHA-512
checksum, starts it once to see that it works, and uses it for its reports. It lives in
`~/.local/state/ccfleet/engine/`. A ccusage that you installed with Homebrew or npm is not
changed.

This is on for a new fleet: `autoUpdateCcusage` is `true` in `fleet.json` in your data repo.
**Automatic ccusage updates** in Settings overrides it for one machine. When it is off, the last
downloaded version stays in use.

## Run your own build

If you change ccfleet, you can give your build to all your machines through your data repo. In
your copy of the file, raise `__version__`, then run it from there:

```sh
./ccfleet release
```

Machines only accept this if `fleetUpdates` is `true` in their `config.json`, because whoever can
write to the data repo can then run code on them. It is off unless you turn it on. Fleets from before
1.11 have it on. Every machine with a lower version then switches at its next sync. A
public release with a higher number still replaces it. To stay on your own build, use a version
number above the public ones, such as `9000.1.0`.
