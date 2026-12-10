# ReLoop Dispute Resolver

Instructions for Claude Code when working in this repository.

## Goal
CLI tool that reads orders.csv, carrier_tracking.csv and support_chat.txt and outputs,
per dispute: verdict (refund | deny | escalate), confidence (high | medium | low),
rule_id, a one-line reason, quoted evidence, flags and missing_info.
It must run on NEW, unseen disputes. Policy: data/sample/Dispute_Guidelines.md.
Design spec: docs/DESIGN.md. Deliberate departures from it are recorded in AI_USAGE.md,
WRITEUP.md ("Assumptions to know") and the git log.

## Architecture
1. models.py       pydantic models: Order, Tracking, Message, Fact, Facts, Verdict
2. values.py       tolerant date / price / boolean coercion
3. loaders.py      CSV + chat loading, column aliases, single-case JSON, config
4. chat_parser.py  chat blocks -> Messages ordered by date, then file order
5. normalize.py    dispute category, tracking state, signature match, stall age
6. extract_heuristic.py  offline lexicon fact extractor; also vets LLM answers
                   against the policy's definitions (definition_conflict)
7. extract_llm.py  LLM fact extractor, providers gemini (free tier) and anthropic:
                   JSON-schema output, verbatim-quote check, disk cache in .cache/
8. merge.py        a verified yes from either reader counts; the offline reader's quote
                   wins where both found a fact; records LLM-only facts
9. rules.py        ordered steps: data gate, R5 settlement gate, R1, R2, R3, R4;
                   verdicts resting on LLM-only facts are capped at medium, and a deny
                   on one escalates instead
10. confidence.py  evidence-based confidence, never model probability
11. history.py     Rule 6 pattern flags; can never produce a deny
12. report.py      outputs/verdicts.csv, verdicts.json, report.md
13. cli.py         run / case / explain

## Hard rules
- The LLM NEVER produces a verdict. It only fills the Facts schema.
- Never hard-code order IDs, handles, items, carriers or sample chat text in src/ (a test enforces this).
- One bad case must never crash the run: wrap per case, emit escalate + processing_error.
- Unknown or missing values become "unknown", never a guess.
- Rule 6 history can add flags and lower confidence; it can NEVER produce a deny.
- Stall age is measured against dispute_filed_date, never datetime.now().
- Output must be deterministic: sorted by order_id, stable JSON key order.
- Thresholds and policy switches live in config.yaml.
- API keys come from environment variables only; never write one into a file.
- Commit only when `pytest -q` itself passes; do not pipe its output before checking the exit code.

## Commands
- Run:     python -m resolver run --data-dir data/sample --out outputs --extractor heuristic
- LLM run: python -m resolver run --data-dir data/sample --out outputs/llm_run --extractor llm
- One case: python -m resolver case --json data/examples/new_case.json
- Explain: python -m resolver explain D1009 --data-dir data/sample
- Test:    pytest -q
