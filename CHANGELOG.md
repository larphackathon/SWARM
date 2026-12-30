# Changelog

## 2.2.0 (2026-12-30)

- **Run the tests** on an answer that changed files, in a project that has tests, and see what they said.
- Start a chat afresh, and bring an earlier conversation back. Rename or remove a project. Nothing is
  deleted: removed projects wait under **Projects**.
- **Backup and report** in Settings: one ZIP with projects, chats, missions and memory, without your keys,
  and a short report to copy when something is wrong. Nothing is sent.
- A blocked mission says why, and what you can do. A result says when no other AI reviewed it.
- Every AI account shows whether it can cost money.
- **Preview** opens the pages of your project, and says when nothing answers at an address.
- Files made in the chat are listed under **Outputs** too.
- SWARM says that an app is open only when its window really opened.
- Changes from one AI to another have a reason in plain words. When you ask for Gemini and its model
  stays silent for 20 seconds, SWARM asks another of its models too, and the first answer counts.
- Settings shows the local models that were found but not turned on yet.
- New projects start with Git when Git is installed, so checkpoints work from the first mission.
- First steps in the chat, which you can hide.
- After an answer made a page, its **Preview** button is there at once.
- The website shows all its pages and the download on a phone.

## 2.1.3 (2026-12-30)

- Files that SWARM made can be opened from the chat: click a name to read it beside the conversation.
- **Show in folder** opens the Windows folder with the file selected, from the chat, Files, Projects and
  Outputs. SWARM only shows the file and never starts it.
- A project made from General chat shows its files, instead of an empty page.
- An answer you undid says so, and **Bring it back** restores its files.

## 2.1.2 (2026-12-29)

- Overview uses the whole width: your missions are below your AIs, with their full titles.
- All account boxes have the same width, whichever provider they belong to.
- Settings and Apps use two columns on a wide window.
- The guides say which checks need the repository from GitHub, because the ZIP has no tests.
  `scripts/audit_release.py` now also runs in a downloaded copy, and checks the files in it.

## 2.1.1 (2026-12-29)

- A file that SWARM refuses now always comes with the reason, also on Windows.
- An account is shown as a problem only when its last 3 requests failed within the last hour.
- A page you scroll fades out below the notice about a limit, instead of being cut off there.
- Firefox shows the thin dark scrollbars too.

## 2.1.0 (2026-12-29)

- Find the AI programs on this PC, under **AI accounts** and in the first setup: Claude Code, Codex,
  GitHub Copilot and Google Antigravity. Each one says what is missing and gives the command to copy.
  SWARM installs nothing itself, and uses a program only after your yes.
- Add GitHub Copilot through its own command line program. It answers only messages you send to it,
  in an empty folder without tools, and is asked to stop at 30 AI credits for each message.
- Connect GitHub, Notion, Linear, Todoist, Supabase, Sentry, Hugging Face or any other app with an MCP
  server, under **Apps**. Then ask about it in the chat. Reading runs directly, and before every change
  SWARM shows exactly what would be sent and waits for your yes.
- Create a pull request from the Git page once GitHub is connected.

## 2.0.1 (2026-12-29)

- Fix: Google Antigravity answers again. SWARM sees whether its program is signed in when you
  add it, and on **Check again**.
- The AI that answered last also answers a short follow-up. It changes when you choose or name
  another one, when it cannot answer, or when project work needs a stronger one.
- An AI that takes over reads the last answer in full, and knows who gave it.
- Claude looks on the web when you ask for a link, a download, news or a price. A model on this
  PC gives no address that it was not shown.
- Mark a link as "not checked" when the AI wrote it from memory.

## 2.0.0 (2026-12-29)

The first version to download. Older numbers below are from before the app.

- Update SWARM from its Settings. It asks first, checks the download, keeps your accounts,
  chats and projects, and goes back to the version before when something fails.

- Open links in an answer with a click, in a new tab of the same browser.
- Choose Claude Opus, Sonnet or Haiku in the chat, or ask one by name.
- Use an account that bills each use for a single message when you choose it for that message,
  within its daily limit. SWARM still never moves to one by itself.
- Go on with Sonnet and Haiku when only Opus is at its weekly limit.
- Fix: leave only **Start SWARM** to open in the folder. Windows blocked the second start file in
  a downloaded copy, and its window closed at once.
- Start a new copy with nothing in it: say yes or no to what is found on this PC, add a key,
  sign-in or local model, and start. Nothing found is used before a yes.
- Detect local models, or add one by its address or its model file, and test it in place.
- Send files, folders, photos and video with a message by button, drop or paste. Their size,
  a rough use and who can read them show first. Files that may hold keys are left out.
- Connect FreeLLMAPI, a separate open source app, first. The form explains its three steps.
- See which provider answered behind FreeLLMAPI, when everything behind it is at its limit, and
  which providers may share one limit with it.
- Switch in the chat: "switch to Claude", "switch to my other account" or "switch to
  automatic". SWARM checks the rules, and a lead never sees a key.
- Ask Google Antigravity through its own program. It answers only messages you send to it.
- A second account at one provider no longer takes over at a limit. Another provider does.
- See accounts by provider, with the one in use, the next in line, a button to change by
  hand, and what the provider's rules allow.
- See at a glance how each AI is and how much of its limit is used, in the chat's menu, on
  the Overview and on each account. An amount that nobody reports is said to be unknown.
- Say clearly when an AI runs out, which one took over, and when the first is back.
- Add accounts from cards that tell free, plan and pay per use apart. A key is hidden while
  you type, never shown again, and gone from the page when the form closes.
- Decide about computer actions in the chat itself, with exactly what will run.
- Give the message box the whole width, and shorten the sidebar. The rest waits under More.
- Fix: the general chat no longer disappears from the list while a project's chat is open.
- Start with a double-click on **Start SWARM**. It works for a downloaded copy, says what
  is missing, and takes the next free port when another SWARM is open.
- Answer in the chat with one AI, the lead. A mission begins only for real building work,
  shows its progress in plain words, and keeps the technical steps out of the way.
- Chat without a project. The general chat stands alone, each project has its own chat, and
  what is made in the general chat gets a project of its own.
- Connect more providers: NVIDIA, Cloudflare and Z.ai for free use, Claude Code and Codex on
  your own plan, and OpenAI, Anthropic, xAI, DeepSeek and Mistral, which bill each use.
- Use an account that bills only when you pick it or allow it, with a daily ceiling.
- Warn below 10%, have the AI write a handover, then change account and model. The time a
  limit renews is remembered after a restart.
- Open an app or website from the chat, after you allow that exact one. Ask for the PC's
  memory and get it at once, without an AI.
- Never follow a redirect with a key, and never send a saved key to a new address.
- Choose who answers: Automatic, or one AI such as Claude, with the reason when it cannot.
- Show under its own name what another AI said when you ask for it.
- Show at most three AIs at work: the lead, a builder and one specialist. The lead does
  the work itself unless it judges that another AI is better at a part.
- Keep the same lead for a conversation, and change it only when it cannot go on.
- Let a local model answer small messages first, and pass anything harder on.
- Tell a new user to connect an account instead of starting a local model that is not there,
  and find the models of keys that are already in Windows.
- Fix: a local model alone no longer counts as a connected account in the first steps.
- Run tests only when you ask for them or the lead needs them.
- Send an answer back when it says that something was made or changed and nothing was.
- Fix: when a model sent several edits to one file, only the first was saved.
- Fix: files over 32 KB were invisible to every model, also those it had written itself.
- Give each AI a mark of its own beside its name, and a lit one to the lead, in place of
  letters. The steps Plan, Build, Check and Review are no longer shown above a mission.
- Show on Overview which AIs can work now, and what is wrong with the others.
- Add a setting that starts a local model when SWARM opens. It is off by default.
- Let any suitable local model plan computer actions, not only Muse.
- Put SWARM under the MIT license. The fonts keep their own.
- Open the finished page, README or program first in the preview, and tests last.
- Name the account at work for Claude and local models.
- Rewrite the README for new readers, with current pictures and a plain list of what
  works and what is not ready.
- Say a finished mission's result once in its chat, not three times.
- Open on a chat for each project: say what you want, follow each mission in its own
  chat, and see finished work open beside it. A first use is led through two steps.
- Add pages for the engine: Git, models on this PC, handoffs, limits and credit of each
  account, Claude as the lead, and what SWARM may do on its own.
- Show the project's name, not its Windows path, for a mission outside SWARM's folder.
- Split the website into an introduction and a preview. The preview is the app's own
  interface in the browser with sample data. Nothing runs there.
- Show messages above dialogs and beside the mission drawer, never over its buttons.
- Let Claude Opus or Sonnet lead missions through the owner's own Claude Code, with a
  limit per mission and an off switch. Choose another lead by its record when Claude
  cannot, and say why.
- Track what providers report about each account, rest accounts that share a limit
  together, and retry on another account only when that is allowed.
- Record every handoff with its reason and what went along, and search them all.
- Start, check and stop the local models, behind fixed memory limits.
- Add settings for what SWARM does on its own, for all missions or one.
- Add Git: status, diffs, branches, checkpoints, going back, merges and pushes.
- Add the SWARM app: missions with a lead, specialists, real tests, repair and
  independent review, plus accounts, memory, outputs and computer actions.
- Redesign the interface with one navigation, search, phone layouts, and loading,
  error, locked and offline states.
- Require the unlock key for reading as well as changing. Previews can open only
  their own project.
- Keep known models when a provider's catalog is briefly unavailable.
- Give other providers a turn after repeated failures, and do not count instant
  rate limit refusals against a mission.
- Report pages that cannot start when opened from disk, and run JavaScript tests that
  a repair adds.
- Make the lead model point to a fault in the current code before it can reject work,
  and let a repair answer that a fault is already fixed.
- Read a complete model answer even when stray text follows it.
- Refine the interface: consistent buttons with a busy
  state, and problems shown beside the field. The accent choice in Settings is gone.
- Show each mission's step, what it waits for, what needs the owner, recovery, and
  which models are available. Add mission switching, history search and a problem filter.
- Keep half-typed notes, folder paths and goals when a page refreshes or a save fails.
- Redesign the app around its work: a sidebar with four groups, a status bar, and pages
  for the overview, missions, approvals, activity, specialists and models. A mission has
  one page with its plan, work, checks, changes and events. Old addresses still open.
- Draw a mission's team as a map of what waits for what, and add a searchable log of
  every event.
- Say "Not tested yet" for models that were never asked, and "Too few to judge" for
  models with few results.
- Give the app and the website one design of smoked violet glass, from one shared set of
  colors, fonts and motion. The app can be dark, light, or the same as Windows, with less
  glow or motion on request.
- Show missions on Overview as capsules with their last message, open a mission's
  conversation in a drawer beside them, and chart recorded steps over time.
- Keep the keyboard in Find, so that Enter cannot overwrite a match in an open file.
- Count only models that can take work now, show every unfinished mission on Overview,
  and lay out wide tables for tablets.
- Add Resources: what each provider can take now, agents at work, resting models, and a
  searchable history of every change from one model to another, with its reason.
- Rebuild the website with accounts, costs, security, questions and guide pages.
- Do not repair a command-line program for printing its usage when it is started
  without arguments.
- Answer a refused request properly instead of dropping the connection.
- Record a removed queued mission as cancelled, and show one that lost its place in
  the queue as interrupted so it can be resumed.
- Credit each specialist, the reviewer and the lead for their own finished work, and
  count requests for accounts that come from environment variables.
- Treat one model served by two providers as the same model when choosing an
  independent reviewer.
- Keep both settings when two are changed at the same moment.
- Add installation, configuration, security and troubleshooting guides.
- Add local continuity checkpoints, quota observations and a read-only dashboard.
- Keep provider credentials and runtime evidence outside the source release.
- Add a release scanner and synthetic provider fixtures for tests.

## V1.0.0 — Initial resource-aware execution foundation

- Explicit JSON task plans and dependency validation
- Bounded parallel execution (maximum two)
- OpenCode and Claude Code CLI adapters
- Atomic state persistence and JSONL event log
- Per-task logs and bounded retries
- Optional CPU/RAM dispatch guard
- Conservative model roster with unverified NVIDIA and local Qwen disabled
- Security, approval, architecture, and operator documentation

## V1.1.0 — Expanded model pool and adaptive concurrency

- Added dedicated profiles for all 25 supplied NVIDIA and OpenCode free-route model IDs.
- Added model catalogue with cautious role recommendations and validation status.
- Kept unverified profiles analysis-only; no file-edit or shell permissions by default.
- Raised scheduler hard ceiling to four; default concurrency three, with stricter CPU/RAM dispatch thresholds.
- Added provider concurrency policy placeholders; exact rate limits remain unknown and are not invented.
