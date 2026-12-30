# Dashboard

```sh
ccfleet
```

It fills the terminal window and redraws when you resize it. To look around with
made-up data, run `ccfleet demo`.

## What you see

The large number belongs to whatever is selected. The sentence next to it says what
it is and how it compares with your usual day, week or month. "Usual" is the average
of the 7 days, 4 weeks or 3 months before it.

Below it are a chart and the list behind the chart. In a window at least 128 columns
wide, a panel on the right shows the token kinds and models of the selected row. In a
narrower window, press Enter for it. "35% fast" next to a model means that 35% of its
tokens were used in fast mode, which costs more.

## Keys

| Key | |
|---|---|
| `←` `→` `Tab` `1`–`7` | Daily, Weekly, Monthly, Lifetime, Sessions, Blocks, Devices |
| `↑` `↓` `PgUp` `PgDn` `Home` `End` | move the selection |
| `Enter` | details of the selected row, in narrower windows |
| `t` | measure cost or tokens |
| `c` | per period, or cumulative since the first recorded day |
| `f` | one model family at a time |
| `x` | every token column, or just the essentials |
| `o` | sort sessions by cost or by time |
| `d` | in Devices: [remove or restore](#retired-devices) the selected one |
| `$` | show costs in another currency |
| `r` | reload |
| `y` | sync this device now |
| `s` `a` `m` | settings; Codex account usage; all other commands |
| `?` `q` | all keys; quit |

You can click tabs, bars and rows, and scroll with the wheel.

## Views

- **Daily, Weekly, Monthly**: your usage per period. Weeks start on Monday.
- **Lifetime**: everything since the first recorded day, and each model's part of it.
  The chart is cumulative. Select a model to see its own curve, when you first and last
  used it, and on how many days.
- **Sessions**: one row per session, the most expensive first.
- **Blocks**: Claude's 5-hour billing windows, across all machines together.
- **Devices**: what each machine contributed and when it last synced. `▲` marks one
  that has not synced for 20 days; usage since then is not in any total. A session
  that was copied between machines counts once in the total, so the total can be
  slightly lower than the sum of the rows.

### Retired devices

To take a machine you no longer use off the list, select it in Devices and press `d` twice, or run:

```sh
ccfleet devices remove old-laptop
```

You can do this from any machine, and it disappears from the list on all of them. **Its usage
history stays** in your repo and in every total. If the machine syncs again, it is back on the
list by itself.

`x` in Devices, or `ccfleet devices --all`, also shows the removed ones. To put one back by hand,
press `d` on it or run `ccfleet devices restore old-laptop`.

If two devices have the same name, ccfleet asks which one you mean. Give the folder in your repo
instead, such as `devices/old-laptop`.

## Colours

Each model family has its maker's colour, and each model in it a slightly different
shade. A model keeps its colour in every view. Makers with a black-and-white logo
get your terminal's text colour. A colour too close to your background is made
lighter or darker until it can be seen.

A share too small to draw is left out of a bar or column. The list of models next to it
still has it.

Background and text colours come from your terminal's theme. `NO_COLOR` and the
**Terminal color** setting are respected.

## Terminals

In terminals with the Kitty graphics protocol (Ghostty, Kitty, WezTerm), panels, bars
and large numbers are drawn as pixels. Others, and tmux, show the same layout in block
characters. On Windows, `ccfleet` opens a menu
with tables instead, which you scroll with the arrow keys.

## When the numbers refresh

The dashboard pulls the other machines' data when it opens and when you press `r`. It
does not refresh by itself. A background thread fills the views, starting with the one
you are on. After that, moving around or resizing does not run ccusage again, and the
program waits for a key without polling.

While it is open, unchanged daily, weekly and monthly results are reused for up to a
minute, in memory only. `r` clears them.

## Settings

Press `s`, or run `ccfleet settings`. Changes are a draft until you choose **Save
settings**; Cancel or Esc discards them. [Configuration](configuration.md) explains
each setting.

## Open it as `ccusage`

If you are used to typing `ccusage`, a checkout of this repo has a launcher with that
name:

```sh
git clone https://github.com/scotej/ccfleet
export PATH="$PWD/ccfleet/bin:$PATH"
ccusage
```

Put the `export` line with the absolute path in your shell configuration to keep it.
Leave the launcher in the checkout. It finds the real ccusage further along your PATH
and does not change it. The checkout does not update itself; run `git pull` there.
