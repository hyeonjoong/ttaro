# Changelog

## 0.1.1 (2026-12-30)

Wrong results
- A misspelled field in `--answers` made a desk without check items and showed the known answers to raters. It is refused now.
- `--question criteria.txt` without such a file made the file name the question. It is refused now.
- "Kim" and "kim" counted as two raters, so one person could rate an item twice, or settle an item they had rated.
- When every item agreed, the report gave intervals such as 1.00 to 1.00, even for five items. It gives none now and says why.
- Labels and values such as -1 were exported to CSV as '-1.
- A CSV cell with an unusual line separator (U+2028 and similar) was split into two items, and a JSONL file with one was refused.
- With two CSV columns of the same name, the first was lost without a word. RIS records without an ER line were merged.

Lost text and failures
- Notes and reasons over 2,000 characters were cut without a word. They are refused with a message now, and the page keeps the text.
- A broken character in an item left half a desk that could not be opened or replaced.
- A name with a space at the end broke the rating page and the agent's seat.
- Cells over 131,072 characters, rows of empty cells and, on older Python versions, long questions stopped `init`.
- Clearer messages for files that are not UTF-8 and for broken JSONL lines. The page keeps the line breaks of the question.

## 0.1.0 (2026-12-30)

First release: desks from CSV, TSV, JSONL and RIS, sealed ratings for people (local page) and agents (MCP), settling by someone who did not rate, check items, agreement statistics with intervals and export.
