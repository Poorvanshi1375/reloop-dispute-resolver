# ReLoop Dispute Resolver

## Goal
CLI tool that reads orders.csv, carrier_tracking.csv and support_chat.txt and outputs,
per dispute: verdict (refund | deny | escalate), confidence (high | medium | low),
rule_id, a one-line reason, quoted evidence, flags and missing_info.
It must run on NEW, unseen disputes. Policy: data/sample/Dispute_Guidelines.md.
The full design spec is in docs/DESIGN.md (copy of the design doc). Follow it exactly.

## Architecture (do not deviate)
1. loaders.py      tolerant CSV + chat loading, column aliases, normalisation
                   (date / price / boolean coercion shared with the chat parser lives in values.py)
2. chat_parser.py  chat blocks -> ordered Message(date, speaker_role, text, raw)
3. normalize.py    dispute category + tracking state enums
4. extract_heuristic.py  regex/lexicon fact extractor (offline, first-class)
5. extract_llm.py  Anthropic API fact extractor: JSON schema (structured output),
                   quote must be a verbatim substring or the fact becomes unknown,
                   disk cache in .cache/ keyed on sha256(chat text + prompt version).
                   claude-opus-5-5 rejects `temperature`, so repeatability comes from the cache.
6. merge.py        combine extractors; disagreement on a decisive fact -> flag
7. history.py      buyer / seller / carrier pattern flags over all loaded cases
8. rules.py        ordered steps: data gate, R5 settlement gate, R1, R2, R3, R4, R6 overlay
9. confidence.py   evidence-based confidence, never model probability
10. report.py      outputs/verdicts.csv, outputs/verdicts.json, outputs/report.md
11. cli.py         entry point

## Hard rules
- The LLM NEVER produces a verdict. It only fills the Facts schema.
- Never hard-code order IDs, handles, items or sellers outside tests/ and data/.
- One bad case must never crash the run: wrap per case, emit escalate + processing_error.
- Unknown or missing values become "unknown", never a guess.
- Rule 6 history can add flags and lower confidence; it can NEVER produce a deny.
- Stall age is measured against dispute_filed_date, never datetime.now().
- Output must be deterministic: sorted by order_id, stable JSON key order.
- Thresholds live in config.yaml (STALL_DAYS=7, PATTERN_MIN=3).
- Every verdict carries rule_id + evidence quotes so it can be defended.

## Stack
Python 3.11, pandas, pydantic v2, python-dateutil, pyyaml, anthropic (optional import),
pytest, hypothesis. No web framework, no notebooks, no ML training.

## Commands
- Run:  python -m resolver run --data-dir data/sample --out outputs --extractor auto
- One case: python -m resolver case --json path/to/case.json
- Explain: python -m resolver explain D1009 --data-dir data/sample
- Test: pytest -q

## Definition of done
All golden + adversarial + robustness tests pass in --extractor heuristic mode with
no network; README, WRITEUP.md and AI_USAGE.md written.
