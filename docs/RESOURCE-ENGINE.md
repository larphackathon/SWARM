# How SWARM chooses who works

This guide covers accounts, models, the lead, handoffs, local models, permissions and
Git. The code is in `scripts/auto_swarm*.py`.

## Accounts and limits

SWARM keeps every account you connect, each with its own key. It records what the
provider reports: requests left, when a limit ends, credit, and when a key expires.
A value the provider does not report is shown as unknown. SWARM never estimates it.

Accounts at one provider share a limit group, because most providers count per person
or project. When one of them reaches its limit, the others rest too. Mark an account as
having its own limits only when that is true. SWARM does not move between accounts to
get around a provider's limit. A refused key or a dead connection may always move to
another account.

| Provider | What it reports |
| --- | --- |
| FreeLLMAPI | Requests per minute, and context size per model |
| OpenRouter | Free requests per day, credit and key expiry |
| Gemini | Which limit was reached, and when it ends. Nothing before that |
| Groq | Requests per day and tokens per minute |

## Who answers you

One lead answers every message in the project chat.

| Your message | What happens |
| --- | --- |
| A greeting or a plain question | The local model answers if it runs, else a fast free one. No files change |
| A small job, up to about 400 lines | The strongest free lead does it at once. You can undo it |
| Something bigger | The lead gives its idea in two or three lines and waits for your yes |
| A wish while a build runs | It is passed on to the build |

The lead does the work itself, builds too. It may name one builder and one specialist
when their records show that they are better at a part. A lead stays for the
conversation, and another takes over only when it is busy, at its limit, silent, or
wrong three times in a row. SWARM refuses an answer that says something was made or
changed when no file did. After a build with four or more requirements the lead
reads its own result once and adds what is missing. Tests run when you ask for them, or when
the lead needs one.

### Choose an AI, or ask one by name

At the message box you choose **Automatic** or one AI, such as Claude, Gemini or your
local model. With one AI chosen, only that one answers. When it cannot, SWARM says why and
asks nobody else.

You can also write "ask Claude ..." or "what do Gemini and Qwen think of ...". SWARM sends
your message to each AI you name, at most three, and shows each reply under its real name.
The lead knows which AIs are connected and which can be used now. SWARM refuses an answer
in which one AI claims to speak for another that was not asked.

### Chat without a project

The general chat belongs to no project and does not see your project files. When something
is made there, SWARM creates a new project folder for it and never uses an existing one.
Later wishes in the same chat go on in that folder.

## The lead

Claude Opus leads work when you have Claude Code installed and signed in on this PC, then
Claude Sonnet. SWARM starts your own `claude` program without tools and without any
API key. It never reads your sign-in. This uses your Claude plan:

- for the lead only, never for specialists
- at most 8 requests per mission
- not when 90% of a plan window is used, and not when Claude reports extra usage

Turn it off with **Lead with Claude**. When Claude cannot lead, SWARM ranks the free
models by their record in planning and reviewing, then by size, and the mission records
why that model leads and why Claude does not. This works for you on your own PC. A
public service may not use your Claude plan for other people.

## Specialists

Each task goes to the free model with the best record in that role. A model that
cannot hold the whole request is left out. Hard work, such as architecture, security
and review, prefers larger models. The last tenth of a daily allowance is kept for
when nothing else is left.

## Handoffs

A handoff is recorded when work moves to another account, model, provider, place or
specialist: who stopped, who continued, why, and what went along. Goal, acceptance
criteria, files, earlier attempts and remaining work belong to the mission, so the next
model reads them from there. Search them with `GET /api/handoffs?q=&kind=&mission=`.

## Models on this PC

SWARM can start Qwen and Muse through the project's own start scripts. It needs at least
14 GiB of free memory and 6 GiB of free graphics memory. No setting lowers this. It
starts one model at a time, never a second copy, and calls it ready only after a real
answer. A model that SWARM started ends with SWARM. A model you started yourself is
used while it runs and never stopped.

You start and stop them yourself, or turn on **Start my local model** under Settings.
Then it starts when SWARM opens and stops when SWARM closes. With too little memory SWARM
opens without it, says why, and tries again each minute for 15 minutes. While Qwen runs
it answers small messages first and passes anything harder on.
On 28 December 2026 it was ready 14 seconds after opening and answered in about 2 seconds.
Change **Start a local model** to let a mission start one, or ask you first, when no
cloud model can take the work.
Ollama is used while it runs. SWARM does not start it.

## What SWARM may do on its own

| Setting | Choices | At first |
| --- | --- | --- |
| Switch account | on its own, off | on its own |
| Choose the provider | on its own, off | on its own |
| Choose the model | on its own, off | on its own |
| Lead with Claude | on its own, off | on its own |
| Let the local model answer small messages | on its own, off | on its own |
| Start a big build | on its own, ask | ask |
| Start a local model | on its own, ask, off | off |
| Edit project files | on its own, ask | on its own |
| Run tests | on its own, ask | on its own |
| Hand failed work to another specialist | on its own, ask, off | on its own |
| Continue after a pause | on its own, off | on its own |
| Save Git checkpoints | on its own, ask, off | on its own |

A mission can have its own choices. Paid requests and changes to the protected core have
no setting. Pushing, merging, restoring and discarding always ask.

## Git

Looking at a project never changes it. A checkpoint keeps every file without touching
your branch or staged files, except files that may hold secrets, such as `.env`. Going
back, discarding, merging and deleting a branch need you to type a short text, and
the state before is kept as a checkpoint. Every push asks and names its destination. A
force push stops when somebody else pushed since your last fetch. Missions never push.

SWARM does not run a project's Git hooks and says which it skipped. It drafts a pull
request from your commits and opens GitHub's own page for it. You create and merge it.
