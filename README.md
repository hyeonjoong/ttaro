# ttaro

Independent double rating by people and AI agents. Nobody sees another rater's answer until it is their job to settle a disagreement.

Screening papers, labelling data and coding interviews all rest on two raters who judged separately. With AI agents it is easy to lose that without noticing: the second agent reads the first one's notes, or a person confirms a label that is already on the screen. Then the agreement score measures copying.

Two models are not automatically two opinions either. In a study of over 350 language models, on one leaderboard, two models that were both wrong gave the same wrong answer 60% of the time, and larger, more accurate models had highly correlated errors even across providers ([Kim et al., ICML 2025](https://arxiv.org/abs/2506.07962)).

ttaro (따로, Korean for "separately") is a desk that hands out items, keeps answers sealed, sends disagreements to someone who did not rate them, and reports agreement with intervals.

[한국어 안내](https://github.com/hyeonjoong/ttaro/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/ttaro/blob/main/docs/planning.ko.md)

## Start

```bash
pip install "ttaro[mcp] @ git+https://github.com/hyeonjoong/ttaro"
```

Make a desk from a CSV, TSV, JSONL or RIS file:

```bash
ttaro init papers.ris --labels include,exclude --question criteria.txt
```

`criteria.txt` is a text file of yours that says what raters should decide. A question typed in its place works too.

Take a seat yourself. This opens a page on your computer where keys 1 to 9 give the labels:

```bash
ttaro rate --as kim
```

Give an agent the other seat. Its name and model family are set here by you, not by the agent:

```bash
claude mcp add ttaro -- ttaro --dir /path/to/desk serve --as scout --family claude
```

If ttaro is in a virtual environment, give the full path of the `ttaro` command after the two hyphens. Then ask the agent to rate everything on the desk. When both are done, a third person settles what is left, and you export:

```bash
ttaro settle --as lee
```

```bash
ttaro export final.csv
```

## What it takes care of

- A rater gets one item at a time, in an order of their own, and learns nothing about who else has rated it.
- A label can be corrected until the item has all its ratings, and not after.
- Whoever settles a disagreement cannot have rated that item. They see labels and notes, but not names.
- With `--mixed`, one item never goes to two agents of the same model family. This helps less than adding a person.
- With `--answers FIELD`, items whose answer you already know go to every rater, unmarked, and the report shows how many each got right.
- `ttaro status` shows progress without giving away a label, so a rater can look at it.

## The report

`ttaro report` shows it at any time. From a run with 16 invented study summaries, included in [examples](https://github.com/hyeonjoong/ttaro/tree/main/examples), rated by two Claude Haiku agents and one Claude Sonnet agent in separate seats:

```text
14 of 14 items have all 3 ratings. 1 wait for a decision, 13 are settled.

Agreement before settling, with 95% intervals
  raw agreement         0.95  (0.86 to 1.00)
  Krippendorff's alpha  0.91  (0.70 to 1.00)
  Gwet's AC1            0.90  (0.72 to 1.00)

Pairs
  h1 and h2: 93% agree on 14, Cohen's kappa 0.86, same model family
  h1 and s1: 93% agree on 14, Cohen's kappa 0.86, same model family
  h2 and s1: 100% agree on 14, Cohen's kappa 1.00, same model family
```

The one disagreement was a pooled review of randomized trials, which the criteria did not cover. That is a useful result: the criteria need a sentence about reviews. The high agreement is not evidence that the labels are right. The items were easy and all three raters were one model family, which the report also warns about.

Agreement is computed before settling. Alpha and AC1 are both shown because alpha can be low when one label is much more common. Intervals come from resampling items 1,000 times. When every item agrees there is no interval, because resampling then says nothing about the uncertainty. The formulas are tested against a published example and hand-worked tables.

## Limits

- Answers are kept from raters by the tools, not by encryption. An agent that can read files on your computer could open `.ttaro/desk.db`. Keep the desk outside the folder the agent works in, or give it no file tools.
- Independence also needs separate sessions. One agent session in two seats remembers its own answers.
- The model family is what you typed.
- Labels are treated as categories without an order. For ratings on a scale, weighted statistics would be better, and they are not included.
- It works on one computer. Two people can take turns, or use separate seats at the same time on that computer.
- If you screen for a systematic review, whether an AI agent may count as a second reviewer is a decision for your protocol and your journal.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n auto
```

The core has no dependencies. MIT license.
