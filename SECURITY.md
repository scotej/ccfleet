# Security

## Report a problem

Please report it privately:
[Report a vulnerability](https://github.com/scotej/ccfleet/security/advisories/new).
Only the maintainer sees it. Do not open a public issue for it.

Say which version you use (`ccfleet version`), what happens, and how to make it happen.
Leave out real usage data, tokens and names of private repos.

Fixes are made for the newest release. Installations update to it by themselves, unless
automatic updates are off.

## What counts

ccfleet reads files next to private conversations, pushes to a repo and updates itself.
These are the problems that matter most:

- prompts, replies, tool output, paths or credentials that end up in the data repo, in a
  log or in a request;
- usage data that reaches a public place;
- a way to make an installation run code that is not from a ccfleet release or from its
  owner's data repo;
- a transcript, a file in the data repo or an answer from a server that makes ccfleet run
  commands, or write outside its own folders;
- on a shared machine, reading an account that opted out, or more than its billing fields.

## How updates are protected

`ccfleet` and `release.json` are downloaded from GitHub over HTTPS, and the program must
match the sha256 in `release.json`. This catches a damaged or incomplete download. It does
not protect against someone who can publish releases of this repo, because both files come
from the same place. A workflow builds every release from its tag, and records with GitHub
where the files were built.

Everyone who can push to your data repo can also change the usage in it, and can offer your
machines a newer ccfleet through it. Give nobody access whom you would not let run code on
them. To turn automatic updates off, see [Updating](docs/updating.md).
