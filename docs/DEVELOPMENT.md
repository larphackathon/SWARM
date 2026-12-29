# Development

SWARM uses the Python standard library and plain JavaScript. There is no build step.

Work in a copy of the repository from GitHub. The ZIP that people download has only what
SWARM needs to run: no tests, no website and no release tools.

## Two systems in one repository

| System | Code | Notes |
| --- | --- | --- |
| The app | `Start SWARM.cmd`, `scripts/auto_swarm*.py`, `scripts/ide_assets/` | The product. [Architecture](ARCHITECTURE.md) lists each file |
| Supervised workflow | `scripts/swarm.py`, `scripts/swarm_core/` | Protected. Changes need the owner's approval |

## Run a second copy

A second copy on another port shares the same history and accounts:

```powershell
& ".\Start SWARM.cmd" -Port 8790
```

The server reads interface files on every request, so refresh the page to see a
change. Restart it after changing Python.

## Interface

Read the [product map](PRODUCT-MAP.md) first. It lists every page and where it lives.

- Colors, spacing and components are in `style.css`, explained in the [design system](DESIGN-SYSTEM.md). Use its variables, not new values.
- The accent marks the main action and the current selection. Status uses a colored
  dot and a word, never color alone.
- Four plain scripts share one page, loaded in this order. `ui.js` has the parts every
  page uses. `app.js` has the addresses, sidebar, status bar, projects, files, preview,
  terminal and search. `missions.js` has everything about missions and activity.
  `platform.js` has approvals, specialists, models, accounts, memory, outputs and settings.
- A page is an entry in `PAGES`: its title, note, actions and tabs, and how it opens.
  A control names its action with `data-do="name"`, and the action is `DO.name`.
- Draw with `paint(element, html)`. It changes only what differs, so focus, scrolling
  and half-typed text stay. Give items in a list a `data-k`.
- Put text from models, files or providers through `esc()` before it enters the page.
- Every page needs a loading, an empty and an error state. Check it at 390 pixels wide.

## Rules for changes

- Never accept a model's claim as evidence. Check it in code.
- Keep permission decisions out of prompts.
- Add a test that fails without your change, then follow [testing](TESTING.md).

## Making a release

1. Set the version and date in `config/version.json`.
2. Describe it first in `website/releases.json`, and in `CHANGELOG.md`. Commit.
3. Run `python tools/release.py`. It makes `website/download/SWARM-<version>.zip` from the
   last commit, and writes its size and SHA-256 on the website.
4. Test that exact ZIP on Windows, as a downloaded file. Then commit `website/` and publish.

A published version is never made again. A fix gets a new number.
