# Design system

The app and the website share one look: smoked glass over a near-black canvas, in one
violet hue. Only lightness and transparency change. There is no second color, not even
for states.

Every value is in `scripts/ide_assets/tokens.css`. The website uses a copy of that file,
of the two fonts, the grain and the icon. `python scripts/build_site_docs.py` makes the
copies, and `tests/test_site.py` fails when one is old or when `site.css` has a color of
its own.

Five words decide between two options: **minimal, precise, calm, technical, elegant.**
When something can be removed without losing information, remove it.

## Color

| Use | Name |
| --- | --- |
| The canvas, wells such as inputs and logs | `--void-0`, `--void-1` |
| The glow behind the glass | `--aura-core`, `--aura-halo` |
| Large shells, cards, capsules and pointed at rows | `--glass-tier-1`, `-2`, `-3` |
| Pills: resting, pointed at, chosen and main action | `--glass-pill-rest`, `-hover`, `-active` |
| The edge of every surface, from its lit corner to its far one | `--rim-top`, `--rim-mid`, `--rim-bottom` |
| Text, second text | `--text-1`, `--soft` |
| Times, labels, hints | `--muted` (`--text-3-read`) |
| Disabled words and quiet marks | `--disabled` (`--text-3`) |
| Focus, chart line, counts | `--shade-indicator-bright` |
| Menus, dialogs, the drawer | `--over`, with blur |

Text needs a contrast of 4.5 to 1 and input outlines 3 to 1. `--text-3` is below that
on purpose, so nothing a person needs to read uses it.

**Themes:** the app is dark at first, and can be light or the same as Windows. Light is
the same glass and the same hue on lavender. A new color needs a value in both. The
website's introduction is always dark. Its preview follows the app's theme setting.

## States

All states share the hue, so shape and brightness tell them apart, and a word is always
beside the shape.

| State | Shape |
| --- | --- |
| Not started, free | Ring |
| Done, healthy | Disc |
| Working | Disc with a halo that beats |
| Waiting, resting, needs you | Half disc |
| Failed, refused | Bright diamond, with the reason in words |

## Glass

- A surface has no border. Its edge is a gradient drawn by `::before`, brightest at the
  top left, with one line of light inside the top and a deep, wide shadow.
- Blur is only on what floats over other things: menus, dialogs, the drawer, messages and
  tips. Cards lie on a smooth glow, where blur cannot be seen and only costs graphics
  power that a local model may need.
- The pointer carries a small light. `ui.js` writes its place in `--mx` and `--my`.
- Grain at 2.2% keeps the glow from showing bands.
- **Settings** can make the glow softer or turn it off.

## Type, space and corners

- Plus Jakarta Sans for everything, JetBrains Mono for code, paths, times, counts and
  model names. Both are stored with the app, so nothing is downloaded. Their license is in
  `font-licenses.txt`. Weights 400 and 500 only.
- Sizes: 20 for a page title, 15 for a section, 14 for text, 13 for tables and controls, 12 for labels.
- Corners: 26 for shells, 20 for cards, 14 for rows, and a full pill for buttons and inputs.
- 24 around the window, 16 between the large parts.

## The shell

| Part | Rule |
| --- | --- |
| Sidebar | A sheet of glass, 236 wide, 76 when narrow. Five main pages, then Project and Control. The chosen pill slides |
| Dock | At the bottom of the sidebar: the active project, and the owner menu |
| Page header | Title, one line of explanation, the page's actions, then search and **New mission**. Drawn by `drawHead()` |
| Status bar | What runs, what waits, models, terminal. Never the only place for something |
| Phone | A bar at the bottom with the four most used places and **More**, which opens the sidebar |

## Choosing a layout

| Content | Use |
| --- | --- |
| Missions | Capsules: who works on it, the goal, the last thing said, time and tokens |
| A quick look at one mission | The drawer on the right: its conversation, guidance and pause |
| Many things of one kind | A table. On a phone, `records` turns each row into a block |
| One thing with parts | Tabs in the page header |
| A list and what is selected | Two panes |
| Things that wait for each other | The mission map |
| Things that happened | Rows with times, grouped by day |
| Amounts over time | One line that can be read by pointer or arrow keys |

## Controls

| Kind | Class | Use |
| --- | --- | --- |
| Primary | `btn` | The main action. The brightest pill, one in each area |
| Secondary | `btn secondary` | Other actions |
| Ghost | `btn ghost` | Small actions in a row |
| Danger | `btn danger` | Stopping. `solid` in the question before something is lost |
| Icon | `btn icon` | Needs a name in `aria-label` |
| Small | `btn sm` | Inside tables and toolbars |
| Switch | `switch` | Something that is on or off now. It must change something real |
| Busy | set by itself | A button that sent a request shows a ring and ignores more presses until SWARM answers |

A link goes somewhere. A button does something. More than two actions in a row go into
a menu: `menu(button, items)`. Two to four exclusive choices use `seg`.

## Loading, empty and wrong

- **Loading:** `skeleton()`, in the place of the content. Never over content that is already there.
- **Loading failed:** `failed(element, error, retry)` says so, with **Try again**.
- **Empty:** `empty(title, text, action)` says what will appear and how to make it happen.
- **Wrong input:** `invalid(field, message)` puts the problem at the field and moves focus there.
- **Result:** `toast(message, kind)`. Errors stay longer, and all can be dismissed.
- **Not known:** say so. A model that was never asked is "Not tested yet", not ready or working.

`missionSteps()` in `missions.js` reads the step from the mission's record: plan, build,
check, review, deliver. It never estimates a percentage or a time.

## Motion

Motion answers a person or shows that the work changed. The one exception is the glow,
which breathes once in 16 seconds.

| Speed | Use |
| --- | --- |
| 90 ms | A button gives way when pressed |
| `--fast`, 120 ms | Colors, tips, menus |
| `--slow`, 220 ms | A button rises, groups and dialogs open |
| `--glide`, 320 ms | The chosen pill and the mark of a segment slide, the drawer opens |
| `--state`, 400 ms | A status or a step changes |

All use the curve `--ease`. Nothing moves when Windows asks for less motion, or when
**Reduce motion** in Settings is on.

## Checking a change

The commands here need a copy of the repository. The ZIP has no tests and no website.

Look at 1440, 1100, 820 and 390 pixels wide, in dark and light, with the keyboard
only, and with reduced motion. Then run `python -m unittest tests.test_site`, which finds
controls without an action, addresses without a page and old copies on the website. After
changing a guide or a shared file, run `python scripts/build_site_docs.py`.

## Marks for the AIs

Each AI has a mark (`aiMark` in `ui.js`), with its name and its seat in words beside it.
Known AIs have a shape of SWARM's own, and any other gets one drawn from its name. The lead's mark is lit, the others are glass. They are not the companies'
logos: checked on 28 December 2026, Anthropic, Google, OpenAI, NVIDIA and Groq allow theirs in a
product only with permission. Do not add a logo without that permission.
