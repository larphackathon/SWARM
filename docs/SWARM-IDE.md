# Using SWARM

## Start

Double-click **Start SWARM** in the SWARM folder.

The browser opens with a link that works once and unlocks the page. Without it
the page stays locked, so other programs and web pages can neither read it nor give it orders.
Press Ctrl+C in the black window to stop. A running mission can be resumed.

You start local models yourself, or let SWARM start one when it opens: **Settings**,
**Start my local model**. It is off until you turn it on.

## Ask, or build something

SWARM opens on the **Chat** of your project.

1. Open the project menu at the bottom of the sidebar and choose **New project**, or pick one.
2. Write in the chat and press **Enter**. One AI, the lead, answers. It does small jobs
   itself, shows the files it changed, and **Undo** puts them back. Click a file to read it, or press
   **Show in folder** to find it in Windows. After Undo, **Bring it back** restores the change.
3. For bigger work the lead offers to build it. Press **Build it** to start a mission. The
   lead brings in a builder, and one specialist when needed. If a mission is already
   running, the new one waits for its turn.
4. The chat shows in plain words how far a mission is. It also has its own chat, listed
   beside the main one, where you can tell it something, pause it or stop it.
5. When a mission finishes, the page or file it made opens beside the chat. The
   **Preview** button at the top opens and closes it.

When an answer comes with tests, **Run the tests** runs them. The menu at the top right
of a chat starts it afresh and brings earlier conversations back. It also renames or
removes a project. Nothing is deleted: removed projects wait under **Projects**.

**Technical details** in a mission's chat has every step, and a link to the rest. **Work** draws the team as a map,
**Checks** shows the proof, **Changes** shows every edited line, and **Undo file changes**
in its menu puts the project back. Files you edited since are left alone.

**Overview** shows which AIs can work now, what is wrong with the others, what is running
and what needs you. **Missions** lists
all of them, and **Activity** every event.

A mission is **Done** only when the checks SWARM ran itself passed. If it
is **Blocked**, **Why is this blocked?** shows the reason and what you can do, and
**Resume** continues from there. The result also says when no other AI reviewed it.
**Quick task** uses one coder and suits small jobs.

**Save its notes** in the mission's menu downloads the goal, decisions, tests and file list, so any person or
model can continue the work.

## Backup

**Settings**, **Backup and report** makes one ZIP with your projects, chats, missions and
memory. Keys and accounts are left out. To move to another PC, copy the ZIP to the same
folder there and press **Restore**. It only adds, and never replaces what is there.

## Models and accounts

Add accounts under **AI accounts**. Keys are encrypted by Windows for your user
account, are decrypted only for a request, and are never shown again.

For **FreeLLMAPI**, start its app, copy the unified key from its Keys page and add
a *FreeLLMAPI (gateway)* account. The usual address is `http://127.0.0.1:31415/v1`.
Its authors describe it as for personal use and experiments, and every provider
behind it keeps its own terms.

SWARM uses models it can confirm are free, and your own Claude or Codex plan when you
connect it. An account that bills each use works only when you pick it or allow it. A rate limited account is left alone until its limit resets; SWARM does not
switch accounts to get around limits.
**Models** shows the order, what each model has achieved here and its use, and lets you
prefer or exclude it. **Agents** shows the team and can fix a model for a role.

## Claude as the lead

If Claude Code is installed and signed in on this PC, Claude Opus leads your missions,
then Claude Sonnet. SWARM starts your own Claude Code and never reads its sign-in. This
uses your Claude plan, at most 8 requests in a mission. **Lead with Claude** under
**AI accounts**, **Use now** turns it off. Without Claude, the free model with the best record leads,
and the mission says why.

You can also choose **Claude Opus**, **Claude Sonnet** or **Claude Haiku** beside the message
box, or write "ask Haiku". Then only that model answers. Haiku never leads by itself. With your
own Anthropic key the same three appear, and each use is billed to you.

## Models on this PC

**AI accounts**, **This PC** shows Qwen, Muse and Ollama. Press **Start** when enough memory
is free: 14 GiB, and 6 GiB on the graphics card. Missions use a local model only while it
runs. SWARM stops only what it started.

## What SWARM does on its own

**Settings**, **On its own** lists what SWARM may do without asking, such as changing the
model or saving a checkpoint. Some steps always ask, and paid requests are never made.

## AI programs on your PC

**AI accounts** lists Claude Code, Codex, GitHub Copilot and Google Antigravity, and says for each
whether it is on this PC. Open **How to get it** or **How to sign in**, copy the command into your own
terminal, and press **Look again**. Then choose **Use it**.

Each program keeps its own sign-in, and SWARM never sees it. Copilot and Antigravity answer only when
you pick them at the message box or write, for example, "ask Copilot". Copilot uses the AI credits of
your plan. To rule out extra costs, set the budget for extra use to 0 in your GitHub billing settings.

## Apps

Under **More**, **Apps** connects GitHub and other apps that you use. Then write in the chat, for
example "which issues are open in my GitHub project?" or "add this to Notion".

- **GitHub:** use the sign-in of the GitHub program (`gh`) if it is on this PC, or a token. SWARM
  opens GitHub's token page with the right boxes filled in, and you choose the repositories.
- **Notion, Linear, Todoist, Supabase and Sentry:** press **Connect** and sign in on their page.
- **Another app:** give the address of its MCP server. Its help pages usually name it.

The AIs read in a listed app when you ask for something there. A change waits in the chat and under
**Approvals** with all of its text, one change for each message. An app that you added yourself asks
before reading too, until you change that. **Only look, never change** turns changes off for an app.
Builds, Antigravity and Copilot do not use apps.

## Git

**Git** shows what changed, the history, the branches and the checkpoints of a project.
SWARM saves a checkpoint before and after each mission, and you can go back to any of
them. Merging, pushing and discarding ask you to type a short text first.

## Approvals

| Risk | Examples | What happens |
| --- | --- | --- |
| Low | Read window titles, work inside a project | Runs and is logged |
| Medium | Other folders and apps, any free PowerShell | Waits for your approval |
| High | Delete, send, system changes | Waits for approval and a typed code |
| Blocked | Password stores, SWARM's own files, administrator rights | Always refused |

These rules are code. A model can ask, but cannot approve. Every request is in the
**Log** on the same page, and **Rules** lets you allow more without asking.

To let the operator use apps on the PC, start a local model under **AI accounts**, **This PC**.

## Shortcuts

`Ctrl+K` search and commands, `Ctrl+P` open a file, `Alt+N` new mission, `Alt+M` the current mission, `Alt+A` approvals,
`Ctrl+Enter` start, `Ctrl+B` sidebar, `Ctrl+J` terminal, `Esc` close.

## Limits you should know

- Generated code runs as your Windows user, with secrets removed from its
  environment and limits on memory and processes. That is not a sandbox, so
  review code from a goal that involves files you do not trust.
- Free models are often busy. Missions wait and change model, which can take long.
- The owner terminal is your own PowerShell and is not restricted.

## Tests

The tests are in the repository on GitHub, not in the ZIP.

```powershell
& "$env:LOCALAPPDATA\Python\bin\python.exe" -m unittest discover -s tests
```
