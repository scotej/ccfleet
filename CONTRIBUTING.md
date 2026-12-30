# Contributing

Bug reports, fixes and documentation are welcome. For a larger change, please open
an issue first, so that nobody works on something that will not be merged.

## Report a bug

Use the [bug form](https://github.com/scotej/ccfleet/issues/new/choose). It asks for
the output of `ccfleet status --json`. That contains names of machines, folders and
your data repo, so take them out before you post it.

Security problems go through a [private report](SECURITY.md), not an issue.

## Change something

You need Python 3.9 or newer and git. There is nothing to build.

```sh
git clone https://github.com/scotej/ccfleet
cd ccfleet
./ccfleet demo
HOME=$(mktemp -d) python3 tests/run.py
```

If you use ccfleet yourself, read
[Your own installation](AGENTS.md#your-own-installation) before you run anything else
from the checkout. Without that, it works on your real data and timers.

[AGENTS.md](AGENTS.md) is the guide to the code, for people and for coding agents. The
parts that matter most:

- **Only billing fields leave a machine.** No prompts, replies, tool output, paths or
  credentials.
- **ccusage does the counting and the pricing.** ccfleet hands it complete records and
  adds up nothing itself.
- **One file, no dependencies, Python 3.9.**
- **Changes to the stored format** need a comparison of ccusage's reports before and
  after. AGENTS.md says how.

## Pull requests

- Keep each one to a single change, with a test if it changes behaviour.
- Say what a user will notice, and how you checked it.
- Add a line under `Unreleased` in [CHANGELOG.md](CHANGELOG.md) if users will notice it.
- Update `ccfleet help` and the page in [docs](docs/README.md) along with a command.
- Do not raise the version. The maintainer does that when releasing.
- Use invented data in tests, examples and screenshots. `ccfleet demo` is good for
  screenshots.

Work done with a coding agent is fine. You are responsible for it: read it, run it, and
be able to explain it.

ccfleet has the [MIT licence](LICENSE), and contributions are under the same one.
