# Security guide

## What protects you

| Risk | Protection |
| --- | --- |
| Another device connects | SWARM listens only on `127.0.0.1` |
| Another program or website uses SWARM | Reading and changing both need a key from the one-time link. The request's host and origin are checked |
| A generated page attacks SWARM | Previews run in a sandbox with no access to SWARM, and can open files of their own project only |
| Keys leak | Windows encrypts them for your user. They are removed from logs, prompts, records and the environment of tests |
| A model writes outside the project | Every path is checked in code. SWARM's own files are refused |
| A model fakes success | SWARM runs the tests itself, and weakening a test is rejected |
| Surprise costs | Free models and your own plans are used first. An account that bills each use needs your choice or your permission, checked in code for every request, and has a daily ceiling |
| A key goes to the wrong place | A key is sent only to its own provider over HTTPS. Redirects are not followed, and a saved key is never sent to a new address |
| Unwanted computer actions | Three permission levels in code, with an audit log. A model cannot approve anything |
| An AI does harm in a connected app | A sign-in is encrypted like a key, goes only to its app and never to an AI. A change waits for you, shown in full, and text that looks like a key is not sent. What an app says cannot start a build, and cannot run a command without your yes |

## What does not

- **Generated code is not sandboxed.** Tests run as your Windows user with limits on
  memory and processes. They could read your files or use the network.
- **Programs you already run can act as you.** Malware on your account can read what
  you can read, including SWARM's data. It could also ask Windows to decrypt your keys.
- **Keys in Windows variables are not encrypted.** Add them in SWARM instead.
- **Files you attach go to the AI that answers.** SWARM leaves out files that look like keys
  and texts that hold one, but it cannot know every secret. Look before you send.
- **An added model program runs as you.** SWARM starts only a `llama-server` program, without
  a shell, on this PC only and with a key of its own. It checks the program's name and
  answer, not who made it. Use one from llama.cpp.
- **A model on another PC in your network gets your words without encryption.** SWARM asks first.
- **Antigravity may be read by Google, and Copilot by GitHub.** Each gets only messages you send to it
  yourself. Copilot runs in an empty folder without tools, and SWARM never reads its sign-in.
- **Codex can read files.** SWARM starts it in an empty folder, read-only, with its tools
  turned off, and stops it when it begins to use one. That is not a full sandbox.
- **Your goal and the relevant files go to model providers.** Do not use private
  material in missions unless you accept each provider's terms.
- **The terminal is yours.** It is ordinary PowerShell without restrictions. Agents
  cannot use it.
- **What an AI reads in an app goes to the company of that AI.** Use a local model for private text.
- **Whether an action only reads is the app's own word.** SWARM believes it for the listed apps.
- **A free plan is your statement.** SWARM cannot check billing.

## Not built yet

There is no remote access, sign-in or multi-user separation. Do not publish SWARM's
port through a tunnel, a proxy or a router. The planned remote design connects outward
from your PC, pairs each device and records every action.

## If a key leaks

Revoke it on the provider's website first. Then create a new one and use **Replace
key**. Do not restore a key from a backup.

To report a vulnerability, see [SECURITY.md](../SECURITY.md).
