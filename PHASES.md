# ReLoop Dispute Resolver - Build Phases

Follow these phases in order. Review diffs and run `pytest` after each phase before moving on.

## Phase 1 — Scaffold and Models

**Task:** Read CLAUDE.md and docs/DESIGN.md. Create the repo layout, pyproject with dependencies, config.yaml, and models.py with pydantic models: Order, Tracking, Message, Fact (value yes/no/unknown, quote, message_date, source), Facts (all fields from the Rule engine spec), Verdict (order_id, verdict, confidence, rule_id, reason, evidence, flags, missing_info, review_priority, extractor_used). No logic yet. Add a smoke test that imports everything.

**Files to create:**
- `src/resolver/models.py` - Pydantic models
- `tests/test_smoke.py` - Import smoke test

**What to test:**
- All imports work
- Models can be instantiated
- Pydantic validation works

---

## Phase 2 — Loaders and Chat Parser

**Task:** Implement loaders.py and chat_parser.py with every tolerance listed under 'Format and robustness cases' in docs/DESIGN.md. Build the fixtures in tests/fixtures/formats/ and write test_loaders.py and test_chat_parser.py first, then make them pass. Missing required columns must raise a clear error naming the column.

**Files to create:**
- `src/resolver/loaders.py` - CSV loading with column aliases
- `src/resolver/chat_parser.py` - Parse chat blocks into Messages
- `tests/test_loaders.py` - Loader tests
- `tests/test_chat_parser.py` - Chat parser tests
- `tests/fixtures/formats/` - Format drift samples

**Key tolerances:**
- Column names with spaces/case variations
- Multiple date formats (YYYY-MM-DD, MM/DD/YYYY, etc.)
- Chat headers: `=== D1001 ===`, `--- D1001 ---`, `Order D1001:`, `#D1001`
- Multiple speakers: Buyer, buyer, Seller, Support, System, handles
- Wrapped messages, blank blocks, Windows line endings

---

## Phase 3 — Normalisation

**Task:** Implement normalize.py: dispute category and tracking state exactly as the tables in the Rule engine spec, including the stall calculation against dispute_filed_date and the misdelivered and address notes. Unit-test every enum value and the unknown fallback.

**Files to create:**
- `src/resolver/normalize.py` - Category and tracking state normalization
- `tests/test_normalize.py` - Normalization tests

**What to normalize:**
- Dispute categories: non_receipt, not_shipped, wrong_item, damaged, not_as_described, counterfeit, other
- Tracking states: never_shipped, lost, stalled, in_transit, misdelivered, delivered_signed, delivered_unsigned, unknown
- Stall age calculation against dispute_filed_date (not today)

---

## Phase 4 — Heuristic Extractor

**Task:** Implement extract_heuristic.py. Per message, using speaker role and date order, detect each Facts field with lexicons plus negation handling (a negation word within 3 tokens before a receipt verb cancels it). receipt_names_item = an item-name token from orders.csv appears in the message. Retraction requires an explanation phrase (mixed up, different package, another order, wasn't mine), not a bare non-receipt claim. An offer phrased as a question is remedy_offered, not seller_granted_full_refund. Every yes fact stores the exact quote. Write table-driven tests from the 20 chats and fixtures A07, A08, A11-A13.

**Files to create:**
- `src/resolver/extract_heuristic.py` - Offline heuristic extractor
- `tests/test_extract_heuristic.py` - Heuristic tests with golden data

**Key logic:**
- Message ordering by date, then file order
- Speaker role detection (Buyer, Seller)
- Lexicon-based detection with negation handling
- Quote extraction and validation
- Retraction detection (explanation phrases only)

---

## Phase 5 — Rules, Confidence, History, Report, CLI

**Task:** Implement rules.py, confidence.py, history.py, report.py and cli.py exactly per the Rule engine spec, steps 0-6 in order, with the cross-cutting checks. Then create tests/golden/expected.csv from the golden table in docs/DESIGN.md and make test_golden.py pass in heuristic mode. If a golden case fails, fix the general logic; never special-case an ID. Report which spec line each fix relates to.

**Files to create:**
- `src/resolver/rules.py` - Ordered rule engine (steps 0-6)
- `src/resolver/confidence.py` - Evidence-based confidence calculation
- `src/resolver/history.py` - Rule 6 pattern detection
- `src/resolver/report.py` - Output generation (CSV, JSON, markdown)
- `src/resolver/cli.py` - CLI entry point
- `tests/test_rules.py` - Rule tests
- `tests/test_golden.py` - Golden case tests
- `tests/golden/expected.csv` - Expected verdicts

**Rule steps:**
0. Data gate (order exists, tracking for non_receipt/not_shipped)
1. Settlement gate (R5 - full refund or accepted remedy)
2. Rule 1 - Not delivered (never_shipped, lost, stalled, misdelivered)
3. Rule 2 - Seller admits error
4. Rule 3 - Delivery confirmed (non_receipt only)
5. Rule 4 - Not enough to decide
6. Rule 6 - History overlay

---

## Phase 6 — LLM Extractor and Merge

**Task:** Implement extract_llm.py with the anthropic SDK: model name from config, temperature 0, a system prompt that defines each Facts field with one positive and one negative example, JSON output validated by pydantic, retry once on invalid JSON, verbatim-quote check, disk cache. --extractor auto uses LLM when ANTHROPIC_API_KEY is set, else heuristic. Implement merge.py: LLM primary, heuristic cross-check, disagreement on a fact the deciding step used -> escalate + extractor_disagreement. test_llm_cached.py uses recorded responses in fixtures, never the network.

**Files to create:**
- `src/resolver/extract_llm.py` - LLM-based fact extraction
- `src/resolver/merge.py` - Merge heuristic and LLM results
- `tests/test_llm_cached.py` - LLM tests with recorded responses

**Key features:**
- Temperature 0, deterministic
- Disk cache with sha256 key
- Quote verification (verbatim substring check)
- Fallback to heuristic if quote missing
- Extractor disagreement detection

---

## Phase 7 — Adversarial and Robustness Suite

**Task:** Create fixtures A01-A22 from docs/DESIGN.md and test_adversarial.py. Add test_robustness.py with a hypothesis property test, a determinism test (two runs byte-identical), and the no-hard-coding grep test. Fix any failures in general logic.

**Files to create:**
- `tests/fixtures/adversarial/` - 22 adversarial case fixtures (A01-A22)
- `tests/test_adversarial.py` - Adversarial case tests
- `tests/test_robustness.py` - Robustness, determinism, no-hard-coding tests

**Test types:**
- Behaviour cases: negation, retraction, chronology, signature matching
- Format cases: CSV/chat drift, BOM, case sensitivity, date formats
- Property tests: hypothesis for random inputs
- Determinism: byte-identical output on two runs
- No hard-coding: grep for order IDs outside tests/data

---

## Phase 8 — Docs and Rehearsal

**Task:** Write README.md (install, run, single-case mode, output columns, extractor modes), WRITEUP.md and AI_USAGE.md using the outline in docs/DESIGN.md. Then write 5 brand-new disputes not in any fixture, run the tool on them, and show the outputs and anything that looked wrong.

**Files to create:**
- `README.md` - Installation, usage, output format
- `WRITEUP.md` - Approach, results, what was hard, data wish-list
- `AI_USAGE.md` - How AI was used in design and implementation
- `tests/fixtures/new_cases/` - 5 brand-new test cases

**Documentation sections:**
- Install: `pip install -e .`
- Run: `python -m resolver run --data-dir data/sample --out outputs`
- Single case: `python -m resolver case --json case.json`
- Explain: `python -m resolver explain D1009 --data-dir data/sample`
- Output columns: verdict, confidence, rule_id, reason, evidence, flags, missing_info, review_priority, extractor_used

---

## Acceptance Checklist

- [ ] `pytest -q` passes with no network and no API key
- [ ] Golden: 20/20 verdicts match; confidences within allowed set
- [ ] Adversarial: A01-A22 pass
- [ ] Robustness, determinism, no-hard-coding tests pass
- [ ] `--extractor auto` with key gives same 20 verdicts or flags difference
- [ ] Malformed case produces escalate + processing_error, rest completes
- [ ] `explain <id>` prints facts, quotes, deciding step, flags
- [ ] README lets reviewer run in under 2 minutes
