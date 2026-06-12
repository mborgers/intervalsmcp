# intervals.icu MCP Server — Installation Guide

This guide sets up the intervals.icu MCP server so Claude Desktop can access your training data directly.

---

## Requirements

- **Python 3.10 or higher** — download from [python.org](https://www.python.org/downloads/)
- **Claude Desktop** — download from [claude.ai/download](https://claude.ai/download)
- An **intervals.icu account** with API access

---

## Step 1 — Copy the server files

Place the following two files in a folder of your choice, e.g. `C:\Tools\intervals\`:

- `intervals_mcp_server.py`
- `intervals_icu.py`

---

## Step 2 — Create a virtual environment

Open a terminal in your folder and run:

```bash
python -m venv .venv
```

---

## Step 3 — Install dependencies

```bash
.venv\Scripts\activate
pip install mcp requests python-dotenv pandas
```

---

## Step 4 — Create your `.env` file

Create a file named `.env` in the same folder with your intervals.icu credentials:

```
ICU_ATHLETE_ID=iXXXXXX
ICU_API_KEY=your_api_key_here
```

**Where to find these:**

1. Log in to [intervals.icu](https://intervals.icu)
2. Go to **Settings → API**
3. Copy your **Athlete ID** and **API Key**

---

## Step 5 — Configure Claude Desktop

Open (or create) the Claude Desktop config file:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |

Add the following — replace the paths with your actual folder location:

```json
{
  "mcpServers": {
    "intervals-icu": {
      "command": "C:/Tools/intervals/.venv/Scripts/python.exe",
      "args": ["C:/Tools/intervals/intervals_mcp_server.py"]
    }
  }
}
```

> **Important:** Point `command` to the Python inside `.venv`, not the system Python. On macOS use `.venv/bin/python`.

> **Note:** Credentials are loaded automatically from `.env` — no need to add them to this config file.

---

## Step 6 — Restart Claude Desktop

Fully quit and reopen Claude Desktop. The intervals.icu tools should now appear in the tool picker (hammer icon).

---

## Available tools

Once connected, Claude can use these tools:

| Tool | What it does |
|---|---|
| `get_profile` | Athlete profile: name, FTP, weight, W/kg, max HR |
| `get_recent_activities` | List of recent activities with key metrics |
| `get_activity` | Full detail for one activity: zones, intervals, stream stats |
| `get_wellness_trend` | CTL/ATL/TSB, HRV, resting HR, sleep, weight |
| `get_coach_report` | Detailed coach report per session |
| `get_summary` | Compact overview: profile + form + activity list |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Tools don't appear in Claude | Fully quit and restart Claude Desktop |
| `ModuleNotFoundError: mcp` | Check that `command` points to `.venv/Scripts/python.exe`, not system Python |
| `401 Unauthorized` from intervals.icu | Double-check your API key and athlete ID in `.env` |
| `FileNotFoundError` for server script | Use absolute paths (no `~/` shortcuts) in the config |
| Tools appear but return errors | Check that `.env` is in the same folder as the server scripts |
