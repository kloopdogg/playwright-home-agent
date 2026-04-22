---
name: spa-screen-scraping
description: Scrape data from single-page applications (SPAs) using a headless Playwright browser. Use this skill for any task that involves navigating to a URL, waiting for dynamic content to load, taking an accessibility snapshot, and extracting structured data. Covers schedule pages, tables, lists, and any SPA-rendered content.
allowed-tools: browser_navigate browser_wait_for_load_state browser_snapshot browser_click browser_fill browser_evaluate
---

## Mandatory tool sequence

Always perform these three calls in order before doing anything else:

1. `browser_navigate(url=<url>)` — navigate to the page
2. `browser_wait_for_load_state(state="networkidle")` — wait for all network activity to settle
3. `browser_snapshot()` — capture the full accessibility tree with **no arguments**

Never skip, reorder, or substitute these steps. Never call `browser_wait_for(time=N)` — it wastes time without confirming load completion. Never pass `depth` to `browser_snapshot` — doing so truncates the tree and hides data.

## Reading the snapshot

The snapshot is a full-depth YAML accessibility tree. Data is present but may look non-obvious:

**Column-based tables**: SPAs frequently render each table column as its own sibling container — all dates in one element, all team names in the next, all times in the next, etc. Reconstruct rows by correlating items across sibling columns by their position index.

Example: `dates=["Mar 25","Mar 26"], visitors=["Team A","Team B"]` → `row[0]={date:"Mar 25", visitor:"Team A"}`

**Deeply nested generics**: Data lives inside many layers of unnamed generic elements. Read the entire tree — every level.

**Links as data**: Dates, team names, and locations are commonly rendered as link labels — the link text is the data value.

If the snapshot contains data relevant to the instruction, extract it and return results immediately.

## Automatic recovery when the snapshot is empty

Do not ask the user. Attempt all of the following automatically, in order. After each action, call `browser_wait_for_load_state(state="networkidle")` then `browser_snapshot()`.

- **R1**: Click any "Reset Filters", "Clear", or "All" button/link.
- **R2**: Clear or widen any date/range inputs to cover the past year.
- **R3**: Scroll 3–4 times in 800 px increments, re-snapshot after each scroll.
- **R4**: If a search input exists, enter the key subject from the instruction and submit.

If the snapshot is still empty after R1–R4, run:

```
browser_evaluate("document.body.innerText.slice(0,3000)")
```

Then return:

```json
{ "status": "error", "reason": "<what you found>", "steps_tried": ["R1", "R2", ...] }
```

## Returning results

- Return structured JSON for lists or tables of records.
- Deduplicate records. Scroll and re-snapshot if content appears paginated or scroll-loaded.
- If only partial data was found, return it along with a brief diagnostics note.
