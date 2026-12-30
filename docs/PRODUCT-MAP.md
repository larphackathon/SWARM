# Product map

What SWARM's app does, and where each part lives. It was made by reading every page,
every address the server answers and every action a page can take, before the redesign
of 28 December 2026. Update it when a feature moves.

## What the product is

SWARM turns a goal into checked work. A **lead** decides: it reads the project,
writes requirements and splits the work. **Specialists** execute: each has one task and
its own files. SWARM itself runs the tests, the result says whether another AI looked at it, and
the owner keeps control of the computer. So the interface has four jobs:

1. Start work and see where it stands.
2. Show what needs the owner.
3. Look after the project the work changes.
4. Look after the models and accounts that do the work.

## What was wrong with the old structure

- 16 destinations had the same weight in one list.
- One mission was spread over five places: Mission Control, Changes, the run panel on
  the right, and the Output, Problems and Tests tabs beside the terminal.
- Three pages described models: Models, Usage and Analytics.
- Operator mixed four things: approvals, rules, the log and giving the operator a goal.
- The page for starting work and the page for seeing work were the same page.
- Roles, the core of the product, were visible only as a list of menus under Models.

## Navigation

| Group | Page | Why it is here |
| --- | --- | --- |
| (top) | **New mission**, **Search** | The main action and the fastest way anywhere, from every page |
| Main | Chat | The working view: one chat for the project, its missions beside it, and a preview of what they made. SWARM opens here |
| | Overview | Which AI works, which does not and why, what is running, and what needs you |
| | Missions | Every mission and quick task, and the way into each one |
| | Agents | The lead, the builder and the specialist: what each does, may change, and which model it gets |
| | Activity | Every recorded event, searchable |
| | Settings | Appearance, privacy, shortcuts |
| Project | Files, Git, Outputs, Preview, Memory | Work with what missions made |
| Control | Approvals | What a model may do on this PC. Shows a number when something waits |
| | AI accounts | Capacity, Claude as the lead, accounts and limits, models on this PC, changes of model |
| | Models | Catalog, usage and results of the models |
| (bottom) | Project menu | The active project, which the Project group belongs to |
| | Owner menu | Theme, projects, shortcuts, help |

That is 14 pages instead of 16. The other places are contextual: a mission has its own
tabs, Models has three, Approvals has four.

**Changed on 29 December 2026:** the sidebar shows Chat, Overview, Projects, Missions, AI accounts, Approvals and
Settings, and the rest waits under More. Resources is called AI accounts again, with everything it had.

**Changed on 28 December 2026:** Resources took the place of AI accounts, because the
accounts, their limits and the changes between models belong together. Specialists became
Agents, and the five most used pages stand first.

**Added on 28 December 2026:** Chat, because the owner found it unclear how to work: the
place to ask, the place to follow and the place to look at the result were three pages.
It uses the same records as the mission page. Git, and what SWARM may do on its own under
Settings, came with the engine that does them.

**Rebuilt on 28 December 2026:** how SWARM answers. The owner got a plan, tests and a repair
for a greeting. Now one AI, the lead, answers in the chat, and a mission begins only for
real building work. At most three AIs are shown: lead, builder and one specialist. The
technical steps are kept, under **Technical details**.

**Different from the first proposal:** *Tasks*, *Mainlead* and *Orchestration* are not
pages of their own. A task exists only inside a mission, so a separate page would repeat
the mission. The lead's decisions are the mission's **Plan** tab and the execution is
its **Work** tab, side by side in one place. *Monitoring* is Activity for events and
Overview for health, because SWARM records nothing else to monitor. There is no sign-in
yet, so the bottom shows the owner of this PC and not an invented profile.

## Feature to screen

Kinds: **P** primary navigation, **S** secondary (a tab), **C** contextual, **T** settings.

| Feature | Purpose | Main action | Supporting information | Was | Now | Kind |
| --- | --- | --- | --- | --- | --- | --- |
| Start a mission | Hand a goal to a team | Start mission | Project, model, examples | Home | New mission window, from every page | P |
| Quick task | One coder, small job | Run task | Attempts, review | Home | New mission window | C |
| Queue | Line up missions | Remove from queue | Order | Home | Overview, Missions | C |
| Current work | See the running mission | Open | Step, who is working, last event | Home | Overview, status bar | P |
| Mission list | Find any mission | Open | Status, step, tests, project | Home, History, Mission menu | Missions | P |
| Mission summary | The result, or why it stopped | Resume, undo | How to run, limits, next steps | Mission side panel | Mission, Summary | S |
| The lead's plan | Decisions and requirements | Read | Assumptions, risks, design | Mission side panel | Mission, Plan | S |
| Orchestration | Who does what, in what order | Open an agent | Dependencies, model, files, answers | Mission | Mission, Work | S |
| Checks and review | Proof that it works | Read | Test output, problems, repairs | Mission, terminal tabs | Mission, Checks | S |
| Changes | What was edited | Read | File list, lines | Changes | Mission, Changes | S |
| Mission events | What happened | Filter | Time, role | Mission side panel | Mission, Activity | S |
| Pause, stop, resume, undo, guide | Control a mission | The button | What each will do | Mission, Home | Mission header | C |
| Handoff | Let someone else continue | Save its notes | | Mission | Mission menu | C |
| Approvals | Decide on a computer action | Allow once, deny | Risk, who asked, expiry | Operator | Approvals, Waiting | P |
| Permission rules | What may run | Change a rule | Allowed, asks, refused | Operator | Approvals, Rules | S |
| Computer log | What ran | Read | Risk, requester | Operator | Approvals, Log | S |
| Operator goals | A desktop task on this PC | Start | Steps, offline state | Operator | Approvals, Computer goal | S |
| Pause or stop computer actions | Emergency control | Pause, stop | | Operator | Approvals header | C |
| All events | Watch the system | Filter, search | Level, source, mission | Nowhere, run panel | Activity | P |
| Health | Is SWARM able to work | Open what is wrong | AIs and what is wrong | Run panel, Home | Overview, status bar | P |
| Projects | Choose where work goes | Make active, create | Runs, stack | Projects | Project menu, Projects page | C |
| Files and editor | Read and edit | Save | Tabs, find | Files | Files | P |
| Terminal | Your own PowerShell | Run | Folder, history | Bottom panel | Bottom panel | C |
| Outputs | Open what missions made | Open, download | Runs that changed it | Outputs | Outputs | P |
| Preview | See a page of the project or a local app | Load | Sizes | Preview | Preview | P |
| Memory | Notes agents receive | Add, edit, retire | Source, uses | Memory | Memory | P |
| Roles | Who can do which work | Fix a model for a role | Scope, results | Models, folded | Specialists | P |
| Model catalog | Which models, in which order | Test, prefer, exclude | State, limits, results | Models | Models, Catalog | P |
| Usage | Tokens, limits, cost | Read | Reset times | Usage | Models, Usage | S |
| Results | Which models do well | Read | Success, speed, by role | Analytics | Models, Performance | S |
| Accounts | Connect providers | Connect, test | State, last error, free plan | Accounts | AI accounts | P |
| Capacity and switches | Who works with which model, and why it changed | Read, search | State by provider, resting models | (none) | AI accounts, Use now | P |
| Appearance | Theme and spacing | Choose | | Settings, top bar | Settings, owner menu | T |
| Privacy rules, shortcuts, help | Know the limits | Read | | Settings, Help | Settings, Help | T |
| Search | Go anywhere | Type | Pages, projects, missions, files | Top bar | Sidebar, Ctrl K | P |
| Unlock and offline notices | Security and state | Follow the text | | Full page | Unchanged | C |

Nothing was removed. The old addresses, such as `#operator` and `#history`, still open
the right page.
