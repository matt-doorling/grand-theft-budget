# Grand Theft Budget (`couple-arbiter` Claude plugin)

[![Watch the Grand Theft Budget trailer (1:46)](docs/title-play.jpg)](https://cleanshot.com/share/ZZhc8qd4)

**[▶ Watch the trailer (1:46)](https://cleanshot.com/share/ZZhc8qd4)**

**In a world where every Black Friday deal screams "buy me": one couple, one budget, two wishes. Only one can win. Call the crew.**

Meet the **Couple Arbiter**: two AI advocates, one judge, and one rule: **no argument without idealo evidence.** Real offers. Real prices. Real ratings.

- **The bait:** a deal that looks too good to wait.
- **The twist:** the data checks who is really selling it, on which terms, and where the price has been.
- **The verdict:** what to buy now, what to buy later, and a data trail behind every number.

No guilt. No blame. No fight. **Mission passed.**

> idealo answers "Where is it cheapest?". We answer "What should *we* buy?"

## Why it matters

Money is tight, and affordability is on everyone's mind. When the budget only covers one of two wishes, a purchase quickly turns into a question of whose needs matter more.

Grand Theft Budget takes the heat out of that moment. Nobody has to win the argument, and nobody carries the blame alone: you decide together, based on facts.

This is the side of idealo we want to support: helpful not only for finding the lowest price, but for making things affordable and hard decisions easier.

## In short

A `Claude Code` plugin that settles a purchase dispute. Two advocate agents argue with idealo data, an arbiter agent checks the claims and decides. Every number carries an idealo evidence fact ID or is labelled "assumption". Your case, your numbers, live from idealo. Built with the idealo MCP at the AI Agents Berlin x idealo hackathon, 27 Nov 2026. All output is in English.

## Quick start

You need [Claude Code](https://claude.com/claude-code), `python3`, macOS (the only tested system) and your own idealo MCP login.

### 1. Connect the idealo MCP (own login per person)

```bash
claude mcp add --scope user --transport http idealo https://mcp.idealo.com/mcp --callback-port 6274
```

The server must be named exactly `idealo`. In Claude Code run `/mcp`, choose idealo, then Authenticate.

Account, login, rate limits and tiers: see the official [idealo MCP Server Guide](https://github.com/idealo/mcp-server-guide). The default Trial tier is self-serve via OAuth; for Partner access contact idealo at mcp@idealo.de.

### 2. Get the plugin

From a clone of this repo:

```bash
claude --plugin-dir .
```

Or install from a marketplace:

```text
/plugin marketplace add matt-doorling/grand-theft-budget
```

```text
/plugin install couple-arbiter@couple-arbiter-marketplace
```

Restart Claude Code after installing.

### 3. Run it

Start Claude Code in an empty project folder: the plugin writes its files to `out/` there.

Quick start with arguments:

```text
/couple-arbiter:arbiter 55 inch OLED TV vs washing machine budget 900
```

Without arguments an assistant asks three short questions, one at a time: both first names, what each of you wants to buy, and the total budget. An optional fourth asks how much you can save per month for the second wish; 100 EUR is suggested and used if you skip it. It stays labelled as an assumption. The mission starts right after the last answer. Answers already given in the call are not asked again.

## What you see

1. **Live page.** Right after the interview the page `out/live.html` opens in the browser, straight from disk, with no server. It reloads `out/data.js` about every 1.2 s and fills in progressively:
   - A progress bar shows the current step (1 to 4) and the elapsed time. A run takes about 2 to 3 minutes.
   - Waiting screen, then the briefing (mission bar with budget, people, wishes).
   - INTEL: a live feed of every idealo MCP call as it happens, target cards with product image, offers as dots on a price ladder, price history curves, user reviews.
   - CREW: advocate speech bubbles; the page scrolls to each argument as it arrives, then shows the facts on the arbiter's table and its procedure. Any scroll or click stops the auto-scroll.
   - MISSION PASSED, with a link to the full verdict page. The page then scrolls down to it slowly.
2. **Verdict page** (`out/verdict.html`). Mission bar, MISSION PASSED with verdict and DATA FLIP badge, a decision replay (evidence balance meter, qualitative, not a probability), two target cards with wanted-level stars, price ladder, buy panel with idealo links, assumptions and next step, a collapsible data trail, and a chat widget (bottom right) that streams the original, masked idealo responses ("LIVE DATA").

## How it works

The plugin holds the page framework (HTML templates). The model only writes judgement as JSON.

| Part | Job |
|---|---|
| `scripts/export_live.py` (called by both hooks) | Copies the live page to `out/` and writes the run snapshot `out/data.js` |
| `scripts/log_idealo.py` (hook: PostToolUse, four idealo tools) | Appends masked raw responses to `out/tool-log.jsonl` |
| `scripts/build_page.py` (hook: PostToolUse on Write; builds on `out/verdict.json`) | Builds `out/verdict.html` from template, verdict JSON, evidence files and log |
| `agents/idealo-data` (haiku) | Picks the product, calls the idealo tools and writes `out/pick-a.json` / `pick-b.json` |
| `scripts/build_evidence.py` (run by the Write hook) | Builds `out/evidence-a.json` / `evidence-b.json` with fact IDs deterministically from the logged responses, no model involved |
| `agents/advocate` (haiku) | Argues for one person, only with evidenced numbers |
| `agents/arbiter-judge` (sonnet) | Decides and writes `out/verdict.json` (decision steps, numbers, assumptions, merchants) |
| `skills/arbiter/SKILL.md` | Orchestrates the whole flow |
| `skills/arbiter/verdict-template.html` | Verdict page template |

The hook for idealo logging matches the four tools `search_products`, `get_product_details`, `get_product_offers` and `get_product_price_history`, under any MCP server name.

## Requirements and environment variables

- Claude Code and `python3`. Tested on macOS only; the hooks use `fcntl`, so Windows is not supported.
- idealo MCP login. Partner tier gives more offers, images and user reviews. Trial tier caps at 10 offers and returns less data (one image, no test links or detailed user reviews). See the [idealo MCP Server Guide](https://github.com/idealo/mcp-server-guide).
- `ARBITER_NO_BROWSER=1`: do not open a browser automatically.

## Principles

- No argument without idealo evidence. The couple's own assumptions are labelled as such.
- No statements that a shop is "safe" or "fake", only warning signs. Shops are anonymised as "<Wish> Shop <n>".
- No price monitoring. Nothing is stored outside the project's `out/` folder (gitignored). Shop names are masked in the log.
- Trial and partner terms apply: prototype and demo only.

## Troubleshooting

**Live feed stays empty.** Check the idealo MCP with `claude mcp list`. The hook only logs the four idealo tools.

**Verdict page is missing.** Rebuild it:

```bash
python3 scripts/build_page.py --cwd .
```

**Browser does not open.** Open `out/live.html` manually.

**Inspect raw calls.** The log is in `out/tool-log.jsonl`.

## Known limits

- The terminal interview is sequential: B can see A's answers in the chat.
- The mission title on the verdict page comes from the arbiter (`BLACK FRIDAY` when the products carry that badge, otherwise `THE BUDGET`).
- Tested on macOS only. A clean install from the marketplace on a second machine is not verified.
- Prices are a snapshot. There is no price forecast (only 30 days of history).
- idealo trial and partner terms apply. Prototype and demo only.

## Under the hood

![Under the hood: Alex and Sam, arbiter skill, idealo data agent with the idealo MCP, two advocates, arbiter judge, verdict with data trail](docs/under-the-hood.jpg)
