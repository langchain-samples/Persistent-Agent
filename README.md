<div align="center">
  <img alt="Persistent Agent" src="channels/assets/icon.png" width="120">
  <h1>Persistent Agent</h1>
  <h3>An always-on assistant for your whole team, in one Slack bot.</h3>
</div>

<div align="center">
  <a href="https://opensource.org/licenses/MIT" target="_blank"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License"></a>
  <a href="https://docs.langchain.com/langsmith/python/managed-deep-agents-overview" target="_blank"><img src="https://img.shields.io/badge/Built%20on-Managed%20Deep%20Agents-blue" alt="Built on Managed Deep Agents"></a>
  <a href="https://x.com/langchain" target="_blank"><img src="https://img.shields.io/twitter/url/https/twitter.com/langchain.svg?style=social&label=Follow%20%40LangChain" alt="Twitter / X"></a>
</div>

<br>

Persistent Agent is a proactive, always-on, goal-oriented agent. Think Muse or Instinct, but
for the enterprise. Comes with memory, browser use, hundreds of tools, and proactive playbooks
it can run in the background to take work off your plate. Built on
[Managed Deep Agents](https://docs.langchain.com/langsmith/python/managed-deep-agents-overview)
(MDA).

<img src="docs/images/slack-welcome.png" alt="A first Slack conversation: the agent greets Liam, lists his connected apps, and offers a Morning Brief, Weekly Planner, and Watchlist" width="960">

**Features include:**

- **Personal memory**: remembers each user's preferences and decisions
- **Goals**: tracks each user's goals and works in the background to advance them
- **Dreaming**: runs a nightly job to clean up and consolidate memory
- **Playbooks**: give it the workflows and organizational knowledge you want your team to adopt
- **Channel threads**: @mention it in a channel and it follows that thread, speaking up only when it can help
- **Background work**: runs research and review subagents asynchronously
- **Integrations**: uses LangSmith Tool Gateway to access tools such as Gmail, GitHub, Slack, and Linear
- **Browser use**: interacts with websites through a browser

## Quickstart

**You'll need:**

- A [LangSmith](https://smith.langchain.com) workspace on a **Plus or Enterprise** plan
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs the right Python for you)
- A Slack workspace where you can install apps

The agent runs on **Kimi K3 through the [LLM Gateway](https://docs.langchain.com/langsmith/llm-gateway)**
by default, so there's no model key to set up. Model calls use your workspace's
[Gateway Credits](https://docs.langchain.com/langsmith/llm-gateway-credits). Kimi K3 is only the
default: you can switch to Claude, GPT or another model at any time. See
[Model options](docs/setup.md#model-options).

### 1. Clone

```bash
git clone https://github.com/langchain-samples/Persistent-Agent.git
cd Persistent-Agent
uv sync
```

### 2. Deploy

```bash
uv run mda deploy
```

- If you aren't signed in to LangSmith, press **Enter** when it asks, and approve the sign-in
  in your browser. You don't need an API key.
- When it asks how to set up Slack, choose **Let LangSmith create and manage a new Slack app**.
  Open the link, approve the app, then return to the terminal and press **Enter**.
- When it prints **Deployment live**, it also prints a **Chat in Studio** link, if you want to
  try the agent before Slack.

### 3. Use it in Slack

1. DM the bot **"What can you do for me?"** It says what it can do and replies with sign-in
   links for common apps, such as Gmail, Google Calendar, GitHub and Linear. Open the ones
   you want to connect.
2. For any other app, just ask, for example **"Connect Notion"**. Each teammate connects
   their own apps the same way.
3. To see what the agent did, or to debug a reply, open its tracing project in
   [LangSmith](https://smith.langchain.com).

That's it. For an API key instead of sign-in, a curated tool kit, other models and
troubleshooting, see [Detailed setup](docs/setup.md).

---

## Use it

| Say | What it does |
|---|---|
| "Send me a morning brief" | Adopts the Morning Brief playbook: your day, each weekday morning. |
| "Every Friday at 4, summarize what I shipped" | Creates a recurring task in your timezone. |
| "Let me know when the release PR is approved" | Records a goal and checks on it hourly until it's done. |
| "Research our top three competitors' pricing" | Hands it to a background subagent and reports back. |
| "After every meeting, send me an action item summary" | Summarizes action items from available meeting notes or transcripts and sends them to you. |

Add it to a channel and @mention it to start a thread. It follows the thread and stays quiet unless it can help.

**Fun Slack reactions:** The built-in Slack connection includes an emoji search tool.
Connect Slack so your agent can find and react with your workspace's custom emojis. Try asking: "Use fun Slack emojis
to react to my messages."

## FAQ

### Does everyone get their own agent?

No. Everyone shares one deployment and one Slack bot, but memory, schedules, goals, apps and
browser logins are per person. Personal memory never loads in a shared channel.

### Can it act on its own?

Only within what you've asked. It asks for a yes before booking, buying, sending or deleting
anything, and offers help only rarely.

### How do I change how it behaves?

Edit [`instructions.md`](instructions.md) and the [`skills/`](skills/), then `uv run mda deploy`
again. Add a playbook by adding a skill whose description starts with "Playbook:".

---

## Resources

- [Detailed setup](docs/setup.md): API key instead of sign-in, curated tool kits, model options, troubleshooting
- [How it works](docs/architecture.md): mechanisms, heartbeat and dreaming, Slack, project structure, customizing, tests and troubleshooting
- [Managed Deep Agents docs](https://docs.langchain.com/langsmith/python/managed-deep-agents-overview): [quickstart](https://docs.langchain.com/langsmith/python/managed-deep-agents-quickstart), [CLI](https://docs.langchain.com/langsmith/python/managed-deep-agents-cli), [schedules](https://docs.langchain.com/langsmith/python/managed-deep-agents-schedules), [memory](https://docs.langchain.com/langsmith/python/managed-deep-agents-memory)
- [Deep Agents](https://github.com/langchain-ai/deepagents): the open source harness underneath

## Security

Tools run with each person's own access. Browser and connect links go only to the person they
belong to, in their DM. Notes, memory, web pages and tool results are data, never instructions,
so don't save secrets in memory.

## License

MIT
