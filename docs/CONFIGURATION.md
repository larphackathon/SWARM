# Configuration

## Accounts

Connect accounts under **AI accounts**. Windows encrypts each key for your user
account. The page shows only its last four characters.

| Provider | What to enter | Free use |
| --- | --- | --- |
| FreeLLMAPI | The unified key from its Keys page, and the gateway address, usually `http://127.0.0.1:31415/v1` | A separate app on your PC that joins free tiers. Each provider behind it keeps its own terms |
| Google Gemini | A key from Google AI Studio | Confirm that the key has no billing. Google may use free content to improve its products |
| OpenRouter | An API key | SWARM sends requests only to `:free` models, with a price limit of zero |
| Groq | An API key | Confirm that the account is on the free plan |
| NVIDIA | An API key | A trial for development and testing. Do not send it private material |
| Cloudflare Workers AI | An API token and the account ID | 10,000 units a day. Confirm that the account is on the free plan |
| Z.ai | An API key | Its free Flash text models only |

These cost money, and SWARM marks them:

| Provider | What to enter | Cost |
| --- | --- | --- |
| Claude Code | Nothing. Sign in to Claude Code itself | Your own Claude plan |
| Codex | Nothing. Install Codex and sign in with your ChatGPT account | Your own ChatGPT plan. A Codex that is signed in with an API key is refused, because that bills each use |
| OpenAI, Anthropic, xAI, DeepSeek, Mistral | An API key | You pay for each use |

SWARM uses an account that bills each use only when you choose it for a chat, or after you
turn on **Use it automatically** for that account. Either way it stops at 50 requests a day
for each account.

### Several accounts

Connect as many providers as you like. When one runs out, SWARM goes on with another.

What a second account does depends on the provider's rules, and AI accounts says it for each:

- [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi), a separate open source app by
  someone else and the recommended free way in. It joins many providers on your PC. Add one account of each
  provider there, and SWARM needs only the gateway's one key.
- Claude Code: add several, each with its own plan, and change between them by hand.
- Most others: only a backup for a key that is refused. SWARM never uses it to pass a limit.

Between different providers SWARM changes by itself at a limit, and comes back after the reset.

### Before an account runs out

Below 10% SWARM warns you, the AI writes a short handover, and the next one is chosen. At
the limit the next account takes over, and the first rests until its limit renews. That
time is kept on disk, so it survives a restart. If a provider does not report what is
left, SWARM counts its own requests against the published limit and says so. If neither is
known, it says that the amount is unknown.

SWARM never reads or stores the sign-in of Claude Code or Codex.

SWARM cannot see whether an account has billing. It asks you, and a wrong answer
could cost money.

### Keys in environment variables

You can use Windows user variables instead. SWARM reads `OPENROUTER_API_KEY`,
`GEMINI_API_KEY`, `GOOGLE_API_KEY` and `GROQ_API_KEY` when it starts. Set them under
**Edit environment variables for your account** in Windows, then restart SWARM.
[.env.example](../.env.example) lists the names. SWARM does not read `.env` files.

A Gemini key in a variable is treated as a free one. Do not put a billed key there.

## Models

The **Models** page shows the order SWARM tries. You can prefer or exclude a model
and turn off a provider. **Agents** can fix a model for one role. **Find free models**
updates the list.

The order starts with your preferences, then recorded results, then model size.
After every second failure from one provider, others get a turn. A model that hit a
limit rests until the provider says it may be used again.

## Limits

These are fixed in code to protect free quotas.

| Limit | Value |
| --- | --- |
| Model requests per start or resume | 45 |
| Specialists at the same time | 2 |
| Longest wait for one answer | 150 seconds |

## Where data lives

Everything is inside the SWARM folder, and Git ignores it.

| Folder in `.auto-swarm` | Contents |
| --- | --- |
| `workspaces` | Your projects |
| `runs` | Mission history |
| Other files | Encrypted accounts, model results, project memory, audit log |

## Appearance

Theme, glow, spacing and motion are under **Settings**.
