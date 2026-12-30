<div align="center">

<img src="scripts/ide_assets/icon.svg" width="76" alt="">

# SWARM

**A team of AI models that builds software on your own PC, and keeps going when one of them stops.**

[Website](https://swarm-workforce.vercel.app) &nbsp;·&nbsp;
[Try the preview](https://swarm-workforce.vercel.app/app/index.html) &nbsp;·&nbsp;
[Install](#start-in-five-minutes) &nbsp;·&nbsp;
[Guides](#guides)

[![Checks](https://github.com/larphackathon/SWARM/actions/workflows/ci.yml/badge.svg)](https://github.com/larphackathon/SWARM/actions/workflows/ci.yml)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10_and_11-5b3fa8)
![Python 3.11 or newer](https://img.shields.io/badge/Python-3.11_or_newer-5b3fa8)
![No packages to install](https://img.shields.io/badge/packages_to_install-none-5b3fa8)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/chat-light.webp">
  <img src="docs/images/chat-dark.webp" alt="A finished mission in SWARM: its chat in the middle, and the page it made open beside it">
</picture>

<sub>The project chat, with finished work beside it. Shown with sample data.</sub>

</div>

You write in a chat, and one AI answers: the lead. It answers questions and does small jobs
right away. For something big it tells you its idea first, builds it when you say yes, and
opens the finished page or file beside the chat. Another AI joins only when it is better at
a part, and never more than three work on one project.

The general chat needs no project, and each project has a chat of its own. You can choose who
answers, such as Claude Opus, Sonnet or Haiku through your own Claude Code, or write "ask Gemini" and see its answer under its name.

It runs on free plans of AI accounts that you connect. Free models hit limits all the
time, so SWARM is built for that: when one stops, another gets the goal, the
decisions, the files and the test results, and carries on.

## Why it is different

- **It does not take a model's word for it.** When a model says it changed a file and did
  not, SWARM sends the answer back. When you ask for tests, SWARM runs them on your PC.
- **Models come and go. The mission stays.** Goals, plans, files and
  test results belong to the mission, not to a conversation with one model.
- **You can see who did what.** Every assignment, answer, test run and change of model
  is kept, with the reason.
- **It never moves to a paid model by itself.** Specialists use only models that SWARM
  can confirm are free. What a provider does not report is shown as unknown, not guessed.
- **You stay in charge.** Pause, stop or guide a mission at any time, and undo its changes
  afterwards. Files you edited since then are left alone.

## How it works

```mermaid
flowchart LR
    You([You write]) --> Lead[The lead]
    Lead -- question --> Answer([An answer])
    Lead -- small job --> Change([The change,<br/>with Undo])
    Lead -- something big --> Idea[Its idea]
    Idea -- your yes --> Build[The lead builds it,<br/>with help only where<br/>another AI is better]
    Build --> Done([The finished page<br/>or file])
```

Tests run when you ask for them, or when the lead needs one, and what fails is repaired.

If a model reaches its limit at any step, SWARM picks another one and hands over the
full state. If nothing is available, the mission stops as **Blocked**, says why, and can
be resumed later. Finished work is kept.

![A real mission on Windows, where two models failed and others took over](docs/images/real-mission.webp)

<sub>A real mission on Windows, from an earlier version of the interface. Under Recovery, one
model took too long and another failed, and each was replaced.</sub>

## A look around

| Every step of a mission | Every change of model |
| --- | --- |
| ![The steps of a mission as a map, with who did each one](docs/images/mission-dark.webp) | ![A list of handoffs with who stopped, who continued and why](docs/images/handoffs-dark.webp) |
| Who did which task, with its answer, files and tests | Who stopped, who continued, why, and what went along |

Both show sample data. The [preview](https://swarm-workforce.vercel.app/app/index.html) has
every page of the app, also with sample data. Nothing runs there.

You can connect GitHub, Notion, Linear and other apps, and ask about them in the chat. SWARM
shows you every change it would make there, and waits for your yes.

There is also a file editor, Git with checkpoints and undo, project memory, an activity
log, and light and dark themes.

## Start in five minutes

You need:

- Windows 10 or 11
- [Python 3.11 or newer](https://www.python.org/downloads/)
- one free account: [OpenRouter](https://openrouter.ai), [Google Gemini](https://aistudio.google.com),
  [Groq](https://console.groq.com), or a FreeLLMAPI gateway on your PC

1. Download [SWARM.zip](https://swarm-workforce.vercel.app/download/SWARM.zip), right-click it,
   and choose **Extract All** into a folder you own, such as `C:\Projects`.
2. Double-click **Start SWARM** in the SWARM folder.
3. Your browser opens. Connect your account, create a project, and write what you want.
   A small first goal works best, such as "Build a page that splits a bill, with tests".

Keep the black window open while you use SWARM, and press Ctrl+C there to stop it.
[Installation](docs/INSTALLATION.md) explains each step.

## Which models it uses

| | How SWARM uses it |
| --- | --- |
| **Free cloud models** | Write, repair and review. SWARM ranks them by their own results on your PC |
| **Claude, as the lead** | Optional. If you already use Claude Code on this PC, SWARM can ask it to plan and accept work, on your own plan and at most 8 times a mission. SWARM has no Claude login and never reads yours |
| **Models on your PC** | Optional. You start them, and missions use them while they run |

When Claude is not there, SWARM picks the free model with the best record as the lead.
[How SWARM chooses](docs/RESOURCE-ENGINE.md) has the details.

## What works today

SWARM is early software for one person on one PC. This is where each part stands.

| Part | Status |
| --- | --- |
| Answers and small changes in the chat, with undo | Works. Most take 2 to 10 seconds with real free models |
| General chat, choosing the AI, asking another AI by name | Works. Tried with Gemini, Qwen and Claude Opus, Sonnet and Haiku |
| Builds: idea, your yes, work, repair, resume, undo | Works. Checked on Windows with real free models |
| Replacing a model during a mission | Works. Checked with real changes of model |
| FreeLLMAPI, Gemini and OpenRouter | Works. Checked with real requests |
| Claude as the lead | Worked in two real missions, and twice in the new chat |
| Preview panel and Git pages | New. Checked with test projects and scripted models |
| Switching between two accounts at one provider | Built, but only tested with stand-ins |
| Warning below 10%, handover and switch to another provider | Works. The low level itself was simulated, the answers were real |
| Groq, NVIDIA, Cloudflare and Z.ai | Built, but not yet used with a live account |
| Accounts that bill each use | Built, but only tested with stand-ins. Off until you allow one |
| Codex | Built, but only tested with a stand-in |
| Opening an app from the chat, and reading memory use | Memory works. Opening an app asks you each time |
| A local model that starts with SWARM and answers small messages | Works with Qwen 3.5 9B. Off until you turn it on |
| Letting a model use apps on your PC | **Not ready.** The rules and approvals are tested, but the local model could not finish its task |
| Updating SWARM from its Settings | Works. Tried on Windows from 2.0.0 to 2.0.1 with the published file |
| Antigravity, through its own command line program | Works. It answers only when you pick it or ask it by name |
| Finding the AI programs on your PC | New. Checked on Windows |
| GitHub Copilot, through its own command line program | New. Gave a real answer on Windows. A used-up plan was only simulated |
| GitHub in the chat | New. Read issues and created one with a real account, after a yes |
| Notion, Linear and other apps in the chat | New. Tested with stand-ins, not yet with a real account |
| Remote access, sign-in and teams | Designed, not built |

**Know before you start**

- A build takes from one to several minutes, and longer when the free models are busy.
- A big build can change AI on the way, when a free plan reaches its limit.
- A built page may load something from the internet, although SWARM asks it not to. Check it before you use it offline.
- It suits small projects: command line tools, scripts, and pages that run in a browser.
- It runs on Windows only.

## Safety and privacy

- **Your PC only.** SWARM listens on `127.0.0.1`, and its page needs a one-time link to unlock.
- **Your keys.** Windows encrypts them for your user account. They are kept out of logs and prompts.
- **Your files.** A mission writes only inside its project folder.
- **What leaves your PC.** Your goal and the files a task needs go to the AI providers you
  connect. Leave out private material unless you accept their terms.
- **Generated code is not sandboxed.** Its tests run as your Windows user. Read code that
  handles files you do not trust before you run it.
- **Billing.** SWARM cannot see whether a Gemini or Groq key has billing turned on. It asks
  you, and a wrong answer could cost you money.

The [security guide](docs/SECURITY.md) lists what is protected and what is not. To report a
problem, see [SECURITY.md](SECURITY.md).

## Guides

| | |
| --- | --- |
| [Installation](docs/INSTALLATION.md) | Python, the first start, the first mission |
| [Using SWARM](docs/SWARM-IDE.md) | Every page, permission levels, shortcuts |
| [Configuration](docs/CONFIGURATION.md) | Accounts, keys, models, where your data lives |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Locked page, busy models, blocked missions |
| [How SWARM chooses](docs/RESOURCE-ENGINE.md) | Leads, specialists, limits, handoffs |
| [Architecture](docs/ARCHITECTURE.md) | How the parts fit together |

## For developers

SWARM is plain Python and JavaScript, with no packages and no build step. The tests and
the release tools are in the repository on GitHub, not in the ZIP. From a copy of the repository:

```powershell
py -m unittest discover -s tests
```

The tests use made-up model answers, so they need no keys and contact no provider.

[Development](docs/DEVELOPMENT.md) explains the code, [testing](docs/TESTING.md) the checks,
and [CONTRIBUTING.md](CONTRIBUTING.md) how to propose a change. The older command line
workflow is still included, with [its own guide](docs/SUPERVISED-WORKFLOW.md).

**Next:** stronger isolation for generated code, then
remote access and sign-in. See the [changelog](CHANGELOG.md) for what is new.

## License

SWARM is under the [MIT license](LICENSE). You may use, change and share it, as long as
you keep the copyright notice and the license text.

The two fonts in `scripts/ide_assets` and `website`, Plus Jakarta Sans and JetBrains
Mono, are under the SIL Open Font License. Its text is in
[font-licenses.txt](scripts/ide_assets/font-licenses.txt).
