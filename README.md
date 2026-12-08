# ReLoop Dispute Resolver

A command-line tool that reads `orders.csv`, `carrier_tracking.csv` and `support_chat.txt` and decides each
dispute: **refund**, **deny** or **escalate**, with a confidence level, the guideline rule that decided it,
a one-line reason, quoted evidence, flags and the information that is missing.

It runs fully offline by default. The verdict always comes from readable rules in code; an optional LLM
only reads the chat, and every fact it reports must quote the chat word for word.

- Approach, results and the cases it is least sure of: [WRITEUP.md](WRITEUP.md)
- How AI was used to design and build it: [AI_USAGE.md](AI_USAGE.md)
- Full design spec: [docs/DESIGN.md](docs/DESIGN.md)

## Quick start

Needs Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m resolver run --data-dir data/sample --out outputs
```

The run prints one line per dispute and writes `outputs/verdicts.csv`, `outputs/verdicts.json` and
`outputs/report.md`. On the 20 provided disputes it gives 8 refund, 4 deny and 8 escalate. A committed copy
of that run is in [outputs/sample_run/](outputs/sample_run/report.md).

## Commands

| Command | What it does |
| --- | --- |
| `python -m resolver run --data-dir DIR --out OUT` | Decide every dispute in a folder holding the three files |
| `python -m resolver case --json FILE` | Decide one dispute from a JSON file and print the verdict |
| `python -m resolver case --json FILE --data-dir DIR` | The same, with DIR's disputes as history for Rule 6 |
| `python -m resolver explain ORDER_ID --data-dir DIR` | Show the ordered messages, the extracted facts with quotes, the rule path and the verdict |

Every command also takes `--extractor {auto,heuristic,llm}` (see below) and `--config FILE` (default
`./config.yaml`).

### One new case as JSON

```json
{
  "order": {"order_id": "N201", "buyer_handle": "lena_w", "seller_handle": "retro_threads",
            "item": "Wool Coat", "price_usd": "$180", "dispute_reason": "Never received",
            "dispute_filed_date": "2025-03-20"},
  "tracking": {"carrier": "ParcelEx", "signed_by": "L.WEBER", "delivery_status": "Delivered",
               "delivered_date": "2025-03-14", "delivery_notes": "signed by recipient"},
  "chat": ["[2025-03-15] Buyer: the coat fits perfectly, thanks!",
           "[2025-03-20] Buyer: actually it never arrived, I want a refund"]
}
```

Field names are matched loosely (`Order ID`, `orderId`, `buyer`, `price` all work). `tracking` can be `null`,
and `chat` can be one string or a list of lines, with or without a `=== ID ===` header. Two ready-made
examples are in [data/examples/](data/examples/); `missing_tracking.json` shows the no-tracking path.

## Output columns

| Column | Meaning |
| --- | --- |
| `order_id` | The dispute |
| `verdict` | `refund`, `deny` or `escalate` |
| `confidence` | `high`: a hard signal with no contradiction. `medium`: one weak or contested signal. `low`: sources conflict. For an escalation, how clearly it needs a person |
| `rule_id` | The deciding step: `R0-data`, `R1`, `R1-address`, `R2`, `R3`, `R3-conflict`, `R3-signature`, `R4`, `R4-extractors`, `R5`, or `ERROR` |
| `reason` | One sentence; Rule 6 history notes are appended |
| `evidence` | Quoted chat lines (with date and speaker) and the tracking record, separated by ` \| ` |
| `flags` | For example `conflicting_buyer_statements`, `rule_conflict:R2_vs_R5`, `buyer_pattern`, `carrier_pattern`, `signature_mismatch`, `extractor_disagreement`, `processing_error` |
| `missing_info` | What a reviewer would need to decide, for example `delivery_photo_or_gps`, `ship_date`, `buyer_photos` |
| `review_priority` | `high` when a history pattern touches an escalation |
| `extractor_used` | `heuristic` or `llm+heuristic` |

## Extractor modes

| Mode | Behaviour |
| --- | --- |
| `heuristic` | Offline lexicon and negation rules. No network, no key. Reproduces all 20 expected verdicts |
| `llm` | Claude reads each chat into the same facts; the heuristic runs alongside as a cross-check |
| `auto` (default) | `llm` if `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` is set, otherwise `heuristic` |

In LLM mode:
- **Quotes are checked.** A "yes" fact whose quote is not found in a message from the right speaker becomes "unknown", flagged `llm_quote_unverified`.
- **Disagreements are re-decided.** If the two extractors disagree on a fact the deciding rule used, the case is decided again on the heuristic's reading. It escalates (`R4-extractors`) only if the two verdicts differ, and the reason states both.
- **Failures fall back.** If the API fails for a case, that case falls back to the heuristic with the flag `llm_error`.
- **Answers are cached** in `.cache/`, so a rerun gives the same answer and costs nothing. The model takes no temperature setting, so the cache is what makes reruns repeatable.

To use it, sign in with `ant auth login` or set `ANTHROPIC_API_KEY`, then pass `--extractor llm` (with a
sign-in profile and no key set, `auto` stays offline). Each uncached dispute is one paid API call.
**LLM mode is covered by tests with a fake client but has not yet been run against the live API.**
The `anthropic` SDK is pinned below 1.0, the major version this code was built and tested against.

## Configuration

`config.yaml`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `STALL_DAYS` | 7 | In Transit with no scan for this many days before the dispute date counts as lost |
| `PATTERN_MIN` | 3 | Disputes needed before Rule 6 flags a buyer, seller or carrier pattern |
| `DATE_DAYFIRST` | true | Read `05/01/2025` as 5 January; set false for US month-first dates |
| `UNSIGNED_DELIVERY_CONFIRMS` | false | Policy switch: count an unsigned drop-off ("left at door") as confirmed delivery under Rule 3. On the sample it turns D1003, D1008, D1013 and D1017 into denies |
| `llm.model`, `llm.effort`, `llm.max_tokens`, `llm.cache_dir` | `claude-opus-5-5`, `medium`, 16000, `.cache` | LLM settings |

## How a verdict is made

1. **Load and tidy.** Column names, dates, prices, booleans and chat formats are normalised. Anything unreadable becomes "unknown" and is listed as a warning; one bad case never stops the run.
2. **Read the chat into 13 yes / no / unknown facts.** For example, the buyer confirmed receipt, the seller admitted an error, or a remedy was offered and accepted. Every "yes" carries its quote and date.
3. **Apply the guidelines in order.** The first step that decides wins:
   - **Data gate:** no tracking for a non-receipt claim escalates.
   - **Rule 5 settlement:** a refund already granted, or a remedy accepted and not reopened.
   - **Rule 1:** not delivered (never shipped, lost, stalled or misdelivered), including the address-change timing case.
   - **Rule 2:** the seller admits an error.
   - **Rule 3:** delivery confirmed, by the buyer's own words dated on or after delivery or by a matching signature.
   - **Rule 4:** escalate, naming what is missing.
4. **Rule 6 history** adds pattern flags. It can lower a refund's confidence or raise an escalation's priority; it can never turn a verdict into a deny.

## Tests

```bash
pytest -q
```

There are 373 tests, none of which needs a network or key:
- the 20 expected verdicts
- the 22 adversarial cases from the spec, in `tests/fixtures/adversarial/`
- format-drift fixtures
- LLM-mode tests with a fake client
- hypothesis property tests
- a cross-process determinism test
- a check that no order IDs, handles, items, carriers or sample chat sentences are written into the source

## Layout

```
src/resolver/   loaders, chat_parser, values, normalize, extract_heuristic, extract_llm, merge,
                rules, confidence, history, report, cli
data/sample/    the five provided files, unchanged
data/rehearsal/ five extra disputes used to rehearse unseen cases
data/examples/  single-case JSON examples
tests/          unit, golden, adversarial, robustness and LLM tests
outputs/        generated; outputs/sample_run/ is a committed run on the sample data
```
