# ReLoop Dispute Resolver — Design Debate, Final Verdict & Claude Code Build Brief

Dec 8, 2026 · @Poorvanshi

## Final verdict

**Build a hybrid: extract facts from the chat, then let a deterministic, ordered rule engine decide.** An LLM (or an offline rule-based extractor) only answers fixed yes/no/unknown questions about each chat, with the supporting quote. Plain Python rules that mirror the six ReLoop guidelines turn those facts plus tracking data into refund / deny / escalate, a confidence level and a reason.

Why this wins over the alternatives:

- **Over "send everything to an LLM and ask for a verdict":** that is non-deterministic, hard to defend live, and the policy logic is hidden inside a prompt. Sutriva will ask you to defend specific calls; every verdict here traces to a rule ID and quoted evidence.
- **Over "pure keyword rules":** keyword matching breaks on new wording, and the hidden cases are exactly that test. The LLM handles phrasing; the rules handle policy.
- **Live-demo safety:** the offline heuristic extractor is first-class, not a stub. The tool runs with no API key and no network, and gives the same answers on the 20 provided cases in both modes.
- **Honest uncertainty by design:** missing data, contradicting sources, or the two extractors disagreeing all lead to *escalate* with a named reason, which the brief explicitly rewards.

Scope call: CLI only, no web UI. Python 3.11, pandas, pydantic, pytest. Target 4–5 hours of build time, as the brief asks.

## The problem

The tool reads three data files and outputs, for each dispute, a verdict (refund / deny / escalate), a confidence level and a short reason. It must work on new disputes Sutriva hands over during the call.

| Input | Key fields | What it tells us |
| --- | --- | --- |
| `orders.csv` | order\_id, buyer\_handle, seller\_handle, item, price\_usd, dispute\_reason, dispute\_filed\_date | What is disputed, by whom, when |
| `carrier_tracking.csv` | carrier, signature\_required, signed\_by, delivery\_status, last\_scan\_date, last\_scan\_location, delivered\_date, delivery\_notes | What physically happened to the package |
| `support_chat.txt` | Blocks headed `=== D1001 ===`, lines `[date] Buyer/Seller: text` | What each party admitted, agreed or denied |
| `Dispute_Guidelines.md` | Rules 1–6, applied in order, earliest clear fit wins | The policy to encode |

What is being graded, from the brief: how inputs are organised into an approach, how missing or conflicting data is handled, how results are checked and assumptions stated, and whether the tool generalises. Polish and size are explicitly not scored. "Escalate — insufficient evidence" is a legitimate verdict; a confident guess is worse.

Deliverables: the working tool with run instructions, a short approach-and-results write-up, and a note on what was hardest and what extra data would help.

## Design debate

Three roles argued the design over six rounds: the **Software Engineer (SE)** proposes fast, the **Senior Software Engineer (SSE)** attacks risk and correctness, and the **Group Lead (GL)** rules on each round with the hidden-test call and the 4–5 hour budget in mind.

### Round 1 — Core method

- **SE:** Put all three sources for a case into one prompt, ask an LLM for verdict, confidence and reason. A day of work becomes an hour, and it reads messy chat naturally.
- **SSE:** Rejected. Output changes run to run, the policy lives inside a prompt nobody can audit, and "the model said so" is not a defence on the call. If the API key or network fails live, the tool returns nothing. I propose pure deterministic rules with keyword matching on the chat.
- **SE:** Keyword rules are what the dataset is built to break. D1001 contains "never received" but the buyer already said "just got the camera". Hidden cases will use wording we never saw.
- **GL ruling:** Hybrid. The LLM never decides; it only fills a fixed fact schema with quoted evidence. Rules decide. A rule-based heuristic extractor fills the same schema offline and is a first-class mode, so the tool always runs.

### Round 2 — Trusting the LLM's facts

- **SSE:** An LLM can invent a quote or mark a seller admission that isn't there.
- **SE:** Require every "yes" fact to carry the exact quote and verify it is a substring of the chat. A failed check drops that fact to "unknown".
- **SSE:** Also run the heuristic extractor alongside. If the two disagree on a fact that would change the verdict, don't silently pick one.
- **GL ruling:** Accepted. Quote verification is mandatory. A disagreement on a decisive fact adds the flag `extractor_disagreement` and forces escalate. Temperature 0 and a disk cache keyed on a hash of the chat text make LLM mode repeatable.

### Round 3 — Reading the policy

- **SE:** D1016 (wrong colour, partial refund agreed in chat). Guidelines say the earliest matching rule wins, and Rule 2 (seller error → refund) comes before Rule 5 (don't reopen settled issues). Strictly, that's a full refund.
- **SSE:** That re-litigates a settled dispute, which is exactly what Rule 5 forbids. Rule 5 is about scope, not a remedy.
- **GL ruling:** Rule 5 runs as a **settlement gate** before Rules 1–4, but only when a remedy was offered, the buyer accepted it (or the seller granted a full refund outright), and the buyer did not reopen afterwards. The output flags `rule_conflict:R2_vs_R5` so the choice is visible and defensible.
- **SSE:** D1015. The carrier note says "delivered to street address on file at ship time", which literally fails Rule 1. But the seller agreed to change the address to a PO box before delivery.
- **GL ruling:** The ship date is missing, so we can't tell if the change came before shipping. Escalate, low confidence, lean refund, and list `ship_date` and `label_address` as missing info. This is a model answer for "what the data can't resolve".
- **SE:** D1009. The buyer said "found it", then retracted.
- **GL ruling:** A receipt admission followed by a retraction is a conflict, so escalate. A receipt admission that names the item ("the camera", "the jacket") and is never retracted is strong evidence for denying a non-receipt claim.

### Round 4 — Patterns and history (Rule 6)

- **SE:** quick\_flip99 has four non-receipt claims. Auto-deny them.
- **SSE:** Rule 6 says a pattern is a reason to look closer, not to skip the evidence. All four are also SwiftShip "left at door, no signature", so a carrier problem explains the data equally well.
- **GL ruling:** History is computed over all loaded cases (plus optional prior data) and can only add flags and raise review priority. It may lower confidence on a refund; it can **never** turn a verdict into deny. Unsigned "left at door" with no admission is not "confirmed delivery" under Rule 3, so those four cases escalate.

### Round 5 — Surviving hidden test cases

- **SSE:** The real risk on the call is a crash or a silent wrong answer on a format change: a missing tracking row, a chat block with no dates, a new carrier status, `delivered` in lowercase, a price written `$95`.
- **SE:** Add a normalisation layer: column aliases, case-insensitive enums, a mapping table for tracking statuses with `unknown` as fallback, a tolerant chat parser.
- **GL ruling:** Accepted. Contract: the tool never crashes on one bad case. Each case is wrapped; a failure produces `escalate` with flag `processing_error`. Unknown values become `unknown`, never a guess. A single-case JSON input mode is added so a new case can be fed in quickly on the call.

### Round 6 — Scope and confidence

- **SE:** Add a Streamlit dashboard and an ML classifier trained on the 20 cases.
- **SSE:** Twenty rows can't train anything, and a UI costs hours the brief says won't score.
- **GL ruling:** No UI, no trained model. Confidence comes from the evidence, not from a model probability: **high** = a hard signal with no contradiction, **medium** = one weak or contested signal, **low** = sources conflict. For escalations, confidence means how clearly the case needs a human. Saved hours go into tests.

## Final architecture

Each case flows through one pipeline: load and normalise, extract chat facts with two extractors, verify and merge, then decide in an ordered rule engine. Tracking state and dispute category bypass the extractors and go straight to the rules.

&#91;embedded content: resolver pipeline · 2 extractors, 6 ordered rule steps\]

The LLM box is optional: with no API key the heuristic extractor alone feeds the merge step, and the 20 golden verdicts must still come out the same.

### Data contract between extractors and rules

Both extractors return the same structure, so the rules never know which one ran:

```json
{
  "order_id": "D1009",
  "facts": {
    "buyer_confirmed_receipt": {"value": "yes", "quote": "oh never mind, found it!", "date": "2025-01-19"},
    "buyer_retracted_receipt": {"value": "yes", "quote": "I think I mixed this up with a different package", "date": "2025-01-20"},
    "seller_admits_error": {"value": "no", "quote": null, "date": null}
  },
  "extractor": "heuristic"
}
```

| Module | Job | Guarantee |
| --- | --- | --- |
| `loaders.py`, `chat_parser.py` | Read files, map column aliases, parse chat blocks | Never crashes on format drift; unknown becomes `unknown` |
| `normalize.py` | Dispute category, tracking state, stall age | Measured against the dispute date, reproducible |
| `extract_heuristic.py` | Lexicon + negation fact extraction | Offline, deterministic |
| `extract_llm.py` | Schema-bound fact extraction | Verbatim-quote check, temperature 0, disk cache |
| `merge.py` | Combine extractors | Decisive disagreement forces escalate |
| `rules.py`, `confidence.py` | Ordered policy steps and confidence | Every verdict carries a rule ID and quotes |
| `history.py` | Rule 6 pattern flags | Can never produce a deny |
| `report.py`, `cli.py` | CSV, JSON, markdown report; `run`, `case`, `explain` | Deterministic output order |

## Rule engine spec

The engine evaluates steps in this exact order and stops at the first one that returns a verdict. Every step returns `(verdict, confidence, rule_id, reason, evidence[])` or passes.

### Normalised inputs the rules read

**Dispute category** from `dispute_reason`, keyword map first, LLM fallback, else `other`:

| Category | Example reasons |
| --- | --- |
| `non_receipt` | Never received, not delivered, package missing |
| `not_shipped` | Seller unresponsive – never shipped, no tracking movement |
| `wrong_item` | Wrong item received / shipped, wrong size, wrong colour |
| `damaged` | Damaged on arrival, arrived broken, does not power on, defective |
| `not_as_described` | Not as described, condition worse than listed |
| `counterfeit` | Suspected counterfeit, fake, not authentic |
| `other` | Anything unmatched; always ends in escalate unless a seller admission or settlement applies |

**Tracking state** from `delivery_status` + `delivery_notes` (case-insensitive):

| State | Signals |
| --- | --- |
| `never_shipped` | Label Created, "never picked up", no scans after label |
| `lost` | Lost, Exception with lost, Returned to Sender |
| `stalled` | In Transit with no scan for ≥ `STALL_DAYS` (default 7) before the dispute date |
| `in_transit` | In Transit / Out for Delivery, below the stall threshold |
| `misdelivered` | Notes say wrong / different address, delivered to neighbour without consent |
| `delivered_signed` | Delivered + non-empty `signed_by` |
| `delivered_unsigned` | Delivered, no signature (left at door, mailbox, locker) |
| `unknown` | Missing row, blank or unmapped status |

Stall age is measured against `dispute_filed_date`, never today's date, so results are reproducible.

**Chat facts** (each `yes` / `no` / `unknown` + verbatim quote + message date): `buyer_confirmed_receipt`, `receipt_names_item`, `buyer_retracted_receipt`, `buyer_claims_non_receipt`, `seller_admits_error`, `seller_granted_full_refund`, `remedy_offered` (partial refund / exchange / keep item), `buyer_accepted_remedy`, `buyer_reopened_after_remedy`, `seller_disputes_claim`, `address_change_requested`, `address_change_confirmed`, `buyer_alleges_other_signer`.

### Evaluation order

0. **Data gate.** No order row → skip with error. Order row but no tracking row and category is `non_receipt` or `not_shipped` → escalate, medium, `missing_info: tracking`. A processing exception → escalate, low, flag `processing_error`.
1. **Settlement gate (Rule 5).** Fires only if (`seller_granted_full_refund`) or (`remedy_offered` and `buyer_accepted_remedy`), and `buyer_reopened_after_remedy` is not yes.
   - Full refund granted → **refund, high**, R5.
   - Partial refund / exchange accepted → **deny** (no further refund beyond the agreed remedy), **medium**, R5, flag `rule_conflict:R2_vs_R5` when Rule 2 would also fit.
2. **Rule 1 — not delivered.** Tracking state `never_shipped`, `lost`, `stalled` or `misdelivered` → **refund, high**. If an address change was confirmed in chat and the delivery note says it went to the old / "on file at ship time" address, and no ship date is available → **escalate, low**, flag `address_timing_unknown`, missing info `ship_date`, `label_address`.
3. **Rule 2 — seller admits error** (wrong item, size, colour, condition, packaging, confirmed fault) → **refund, high**.
4. **Rule 3 — delivery confirmed** (category `non_receipt` only).
   - Buyer receipt admission dated on/after delivery, never retracted → **deny**; **high** if it names the item or is backed by a signature, else **medium**.
   - Receipt admission later retracted → **escalate, low**, flag `conflicting_buyer_statements`.
   - `delivered_signed` and signer initials plausibly match the buyer handle → **deny, medium-high** (`medium` if `buyer_alleges_other_signer`).
   - `delivered_signed` with a clear initials mismatch → **escalate, medium**, flag `signature_mismatch`.
5. **Rule 4 — not enough to decide** → **escalate** with named `missing_info`:
   - `non_receipt` + `delivered_unsigned` + no admission → medium; missing `delivery_photo_or_gps`.
   - `in_transit` below stall threshold → medium; reason "too early to call lost".
   - `damaged` / `not_as_described` without admission → medium; missing `buyer_photos`, `pre_ship_condition_record`.
   - `counterfeit` without admission → high (clearly needs an authenticator); missing `authentication`, `seller_proof_of_purchase`.
   - Anything else → low.
6. **Rule 6 — history overlay** (runs after the verdict, never changes it to deny): flag `buyer_pattern` when a buyer has ≥ 3 disputes of the same category in the loaded data; `seller_pattern` for a seller with ≥ 3 admitted errors; `carrier_pattern` when ≥ 3 unsigned non-receipt disputes share a carrier. A flagged refund drops one confidence level; a flagged escalation gets `review_priority: high`.

### Cross-cutting checks

- **Chronology:** a buyer message dated before `delivered_date` cannot count as a receipt admission. Messages are ordered by date, then file order.
- **Extractor disagreement** on any fact used by the deciding step → escalate, flag `extractor_disagreement`.
- **Signature match** is a weak signal only: compare signer initials and surname fragments to the buyer handle; exact proof of identity is never claimed.
- **Thresholds** (`STALL_DAYS`, pattern count) live in `config.yaml` with the defaults above.

**Retraction versus a bare claim.** A later "I never received this" is *not* a retraction of an earlier "just got it"; it is the dispute itself (D1001, D1018 → deny). A retraction must explain the earlier statement away, for example "mixed this up with a different package", "that was another order", "it wasn't mine" (D1009 → escalate).

## Golden expectations for the 20 disputes

These are the expected outputs the spec above produces. They go into `tests/golden/expected.csv`. Tests assert the verdict exactly and the confidence within the allowed set; reasons are not asserted word for word.

| Case | Verdict | Confidence | Deciding step | Key evidence | Expected flags |
| --- | --- | --- | --- | --- | --- |
| D1001 | deny | high | R3 | "just got the camera, looks great" on delivery day; later non-receipt claim | — |
| D1002 | refund | high | R2 | Seller: "I think I mixed up your order" | — |
| D1003 | escalate | medium | R4 | Delivered unsigned, no admission | buyer\_pattern, carrier\_pattern |
| D1004 | refund | high | R5 | Seller: "refunding now" | — |
| D1005 | refund | high | R5 | Seller: "I'll refund you"; tracking stalled 2 days (below threshold) | — |
| D1006 | escalate | medium | R4 | Seller disputes condition; no photos | — |
| D1007 | refund | high | R5 | Seller: "mislabeled the box … refund coming" | — |
| D1008 | escalate | medium | R4 | Delivered unsigned, no admission | buyer\_pattern, carrier\_pattern |
| D1009 | escalate | low | R3 conflict | "found it!" then "mixed this up with a different package" | conflicting\_buyer\_statements |
| D1010 | deny | medium | R3 | Signed S.KAPOOR, buyer sam\_k; buyer alleges other signer | — |
| D1011 | refund | high | R5 | Seller: "packaging was too thin … refunding you" | — |
| D1012 | refund | high | R1 | Label created, never picked up | — |
| D1013 | escalate | medium | R4 | Delivered unsigned, no admission | buyer\_pattern, carrier\_pattern |
| D1014 | escalate | high | R4 | Counterfeit claim; seller denies, no receipt | — |
| D1015 | escalate | low | R1 address branch | Address change agreed 01-30; delivered to address on file at ship time; ship date unknown | address\_timing\_unknown, carrier\_pattern |
| D1016 | deny | medium | R5 | Partial refund offered and accepted | rule\_conflict:R2\_vs\_R5 |
| D1017 | escalate | medium | R4 | Delivered unsigned, no admission | buyer\_pattern, carrier\_pattern |
| D1018 | deny | high | R3 | Signed O.DAVIS; "love the jacket!" 3 days after delivery | — |
| D1019 | refund | high | R5 | Seller: "that's a real fault then – refunding you" | — |
| D1020 | refund | high | R5 | Seller: "grabbed the wrong one … refunding you" | — |

Totals: 8 refund, 4 deny, 8 escalate. For D1016, "deny" means no refund beyond the partial refund already agreed; the reason text must say so plainly.

## Edge cases and adversarial tests

Hidden cases will probe wording, missing data and format drift. Each row below becomes a fixture in `tests/fixtures/adversarial/` with its expected verdict; the suite must pass in heuristic mode with no network.

### Behaviour cases

| ID | Scenario | Expected |
| --- | --- | --- |
| A01 | Non-receipt, no chat block at all, delivered unsigned | escalate, medium |
| A02 | Non-receipt, no tracking row | escalate, medium, missing tracking |
| A03 | Status "Delivered", note "delivered to neighbour at 14B" | refund, R1 misdelivered |
| A04 | Status "Returned to Sender" | refund, R1 |
| A05 | In Transit, last scan 10 days before dispute | refund, R1 stalled |
| A06 | In Transit, last scan 2 days before dispute, no seller reply | escalate, "too early to call lost" |
| A07 | Seller admits fault in new wording: "my bad, packed the wrong colourway" | refund, R2 |
| A08 | Buyer: "received it yesterday, thanks!" then files non-receipt, no retraction | deny, R3 |
| A09 | Buyer receipt message dated *before* the delivered date | not counted as admission → escalate |
| A10 | Signed "J.SMITH", buyer handle "priya\_s" | escalate, signature\_mismatch |
| A11 | Partial refund offered and accepted, then buyer: "actually I want a full refund" | settlement gate skipped → R2 refund |
| A12 | Seller offers refund, buyer never replies, seller's message is only an offer ("want a refund?") | not a grant → falls through to R2/R4 |
| A13 | Negation trap: "I didn't say I got it", "not received yet" | no receipt admission |
| A14 | Damaged claim, seller: "it was fine when shipped" | escalate, needs photos |
| A15 | Counterfeit claim, seller: "you're right, I'll refund" | refund, R5 |
| A16 | Unknown dispute reason "Changed my mind", no admission | escalate (other), low |
| A17 | New carrier name and status "Out for Delivery" | in\_transit handling, no crash |
| A18 | Hinglish chat: "bhai item nahi mila abhi tak" | heuristic: unknown facts → escalate; LLM mode: non-receipt claim |
| A19 | Chat for an order ID not in orders.csv | warning logged, ignored |
| A20 | Duplicate tracking rows for one order | latest `last_scan_date` wins, flag `duplicate_tracking` |
| A21 | Buyer with 3 prior refunds, current case has seller admission | still refund; confidence drops one level, buyer\_pattern |
| A22 | LLM and heuristic disagree on `buyer_confirmed_receipt` | escalate, extractor\_disagreement |

### Format and robustness cases

- **CSV drift:** column names with spaces or different case (`Order ID`, `orderId`), extra unknown columns, missing optional columns, UTF-8 BOM, trailing whitespace, `$95` and `95.00` prices, `Yes/No/Y/N/true/false/1/0` booleans, dates as `2025-01-05`, `05/01/2025`, `Jan 5 2025`.
- **Chat drift:** headers as `=== D1001 ===`, `--- D1001 ---`, `Order D1001:` or `#D1001`; lines with or without `[date]`; speakers `Buyer`, `buyer`, `Seller`, `Support`, `System`, or the actual handle; a message wrapped over several lines; blank blocks; Windows line endings.
- **Required-column failure:** a missing `order_id` column stops with a clear error naming the column, not a stack trace.
- **Property test (hypothesis):** random combinations of statuses, notes and chat facts never crash and always yield a verdict in {refund, deny, escalate} with a non-empty reason.
- **Determinism test:** two runs over the same inputs produce byte-identical output files.
- **No hard-coding test:** grep the source for `D10` order IDs and buyer handles outside tests and data; any hit fails the build.

## Instructions for Claude Code

Create an empty repo, copy the five exercise files into `data/sample/`, paste the CLAUDE.md below into the repo root, then run the phase prompts in order. Review the diff and run `pytest` after each phase before moving on.

### Step 1 — CLAUDE.md (paste into the repo root)

```markdown
# ReLoop Dispute Resolver

## Goal
CLI tool that reads orders.csv, carrier_tracking.csv and support_chat.txt and outputs,
per dispute: verdict (refund | deny | escalate), confidence (high | medium | low),
rule_id, a one-line reason, quoted evidence, flags and missing_info.
It must run on NEW, unseen disputes. Policy: data/sample/Dispute_Guidelines.md.
The full design spec is in docs/DESIGN.md (copy of the design doc). Follow it exactly.

## Architecture (do not deviate)
1. loaders.py      tolerant CSV + chat loading, column aliases, normalisation
2. chat_parser.py  chat blocks -> ordered Message(date, speaker_role, text, raw)
3. normalize.py    dispute category + tracking state enums
4. extract_heuristic.py  regex/lexicon fact extractor (offline, first-class)
5. extract_llm.py  Anthropic API fact extractor: JSON schema, temperature 0,
                   quote must be a verbatim substring or the fact becomes unknown,
                   disk cache in .cache/ keyed on sha256(chat text + prompt version)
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
```

### Step 2 — Repository layout

```
dispute-resolver/
  CLAUDE.md  README.md  WRITEUP.md  AI_USAGE.md  config.yaml  pyproject.toml
  docs/DESIGN.md                 # export of this document
  data/sample/                   # the 5 provided files, untouched
  src/resolver/                  # modules listed in CLAUDE.md + models.py
  tests/
    golden/expected.csv          # the 20-case table from this doc
    fixtures/adversarial/        # A01-A22, one folder per case (3 input files + expected.json)
    fixtures/formats/            # CSV and chat drift samples
    test_loaders.py  test_chat_parser.py  test_normalize.py  test_extract_heuristic.py
    test_rules.py  test_golden.py  test_adversarial.py  test_robustness.py  test_llm_cached.py
  outputs/                       # generated, gitignored except a committed sample run
```

### Step 3 — Phase prompts (paste one at a time)

1. **Scaffold and models.** "Read CLAUDE.md and docs/DESIGN.md. Create the repo layout, pyproject with dependencies, config.yaml, and models.py with pydantic models: Order, Tracking, Message, Fact (value yes/no/unknown, quote, message\_date, source), Facts (all fields from the Rule engine spec), Verdict (order\_id, verdict, confidence, rule\_id, reason, evidence, flags, missing\_info, review\_priority, extractor\_used). No logic yet. Add a smoke test that imports everything."
2. **Loaders and chat parser.** "Implement loaders.py and chat\_parser.py with every tolerance listed under 'Format and robustness cases' in docs/DESIGN.md. Build the fixtures in tests/fixtures/formats/ and write test\_loaders.py and test\_chat\_parser.py first, then make them pass. Missing required columns must raise a clear error naming the column."
3. **Normalisation.** "Implement normalize.py: dispute category and tracking state exactly as the tables in the Rule engine spec, including the stall calculation against dispute\_filed\_date and the misdelivered and address notes. Unit-test every enum value and the unknown fallback."
4. **Heuristic extractor.** "Implement extract\_heuristic.py. Per message, using speaker role and date order, detect each Facts field with lexicons plus negation handling (a negation word within 3 tokens before a receipt verb cancels it). receipt\_names\_item = an item-name token from orders.csv appears in the message. Retraction requires an explanation phrase (mixed up, different package, another order, wasn't mine), not a bare non-receipt claim. An offer phrased as a question is remedy\_offered, not seller\_granted\_full\_refund. Every yes fact stores the exact quote. Write table-driven tests from the 20 chats and fixtures A07, A08, A11-A13."
5. **Rules, confidence, history, report, CLI.** "Implement rules.py, confidence.py, history.py, report.py and cli.py exactly per the Rule engine spec, steps 0-6 in order, with the cross-cutting checks. Then create tests/golden/expected.csv from the golden table in docs/DESIGN.md and make test\_golden.py pass in heuristic mode. If a golden case fails, fix the general logic; never special-case an ID. Report which spec line each fix relates to."
6. **LLM extractor and merge.** "Implement extract\_llm.py with the anthropic SDK: model name from config, temperature 0, a system prompt that defines each Facts field with one positive and one negative example, JSON output validated by pydantic, retry once on invalid JSON, verbatim-quote check, disk cache. --extractor auto uses LLM when ANTHROPIC\_API\_KEY is set, else heuristic. Implement merge.py: LLM primary, heuristic cross-check, disagreement on a fact the deciding step used -> escalate + extractor\_disagreement. test\_llm\_cached.py uses recorded responses in fixtures, never the network."
7. **Adversarial and robustness suite.** "Create fixtures A01-A22 from docs/DESIGN.md and test\_adversarial.py. Add test\_robustness.py with a hypothesis property test, a determinism test (two runs byte-identical), and the no-hard-coding grep test. Fix any failures in general logic."
8. **Docs and rehearsal.** "Write README.md (install, run, single-case mode, output columns, extractor modes), WRITEUP.md and AI\_USAGE.md using the outline in docs/DESIGN.md. Then write 5 brand-new disputes not in any fixture, run the tool on them, and show me the outputs and anything that looked wrong."

### Step 4 — Acceptance checklist

- [ ] `pytest -q` passes with no network and no API key
- [ ] Golden: 20/20 verdicts match; confidences within the allowed set
- [ ] Adversarial: A01–A22 pass
- [ ] Robustness, determinism and no-hard-coding tests pass
- [ ] `--extractor auto` with a key gives the same 20 verdicts as heuristic mode, or flags the difference
- [ ] A malformed case produces escalate + processing\_error, and the rest of the run completes
- [ ] `explain <id>` prints facts, quotes, the deciding step and the flags
- [ ] README lets a reviewer run it in under 2 minutes

### Output format

`outputs/verdicts.csv` columns: `order_id, verdict, confidence, rule_id, reason, evidence, flags, missing_info, review_priority, extractor_used`. Example row for D1009: `escalate, low, R3-conflict, "Buyer confirmed finding the package, then retracted citing a different package; cannot confirm delivery", "[2025-01-19] found it! … | [2025-01-20] I think I mixed this up …", conflicting_buyer_statements, delivery_photo_or_gps, normal, heuristic`.

## Write-up and live-call preparation

### WRITEUP.md outline (one page)

1. **Approach:** facts extracted from chat, ordered rules decide; why not an end-to-end LLM and why not keywords alone.
2. **Results:** 8 refund, 4 deny, 8 escalate on the 20 cases, with the confidence spread.
3. **Where simple rules break:**
   - "Never received" in chat versus the buyer's own earlier, item-specific receipt message (D1001, D1018).
   - "Delivered" or a signature is irrelevant when the dispute is not about non-receipt (D1002, D1007, D1014, D1019).
   - Message order matters: a confirmation followed by a reasoned retraction (D1009).
   - Literal rule text versus intent: "address on file at ship time" (D1015) and rule order versus a settlement (D1016).
   - A buyer pattern that is equally explained by one carrier's unsigned drop-offs (quick\_flip99 / SwiftShip).
4. **Least confident:** D1009, D1015, D1010, D1016, and the four quick\_flip99 cases, each with one line on why.
5. **What the data can't resolve:** ship date and label address (D1015); photos for damage, condition and authenticity (D1006, D1014); delivery photo or GPS for unsigned drop-offs; verified recipient identity for signatures (D1010).

### Challenges note and data wish-list

Hardest part: deciding when the buyer's own words outweigh the carrier record, and when they conflict. Data that would most improve the tool: ship date and label address, carrier proof-of-delivery photos or GPS, dispute photos, verified signer name, historical dispute outcomes per buyer, seller and carrier, and policy coverage for damage and counterfeit claims (the guidelines have no explicit rule for either).

### AI\_USAGE.md

State plainly: the design was argued out and then built with Claude Code from a written spec; the LLM inside the tool only extracts facts with verified quotes; every verdict comes from code you can read; the offline mode reproduces all 20 verdicts. List what you checked by hand (all 20 golden labels).

### Rehearse these before the call

- [ ] Walk one case end to end with `explain D1009`: parsed messages → facts with quotes → deciding step → confidence → flags.
- [ ] Defend D1016: why the settlement gate runs before Rule 2, and that the output flags the conflict.
- [ ] Defend the quick\_flip99 escalations: Rule 6 wording, the SwiftShip confounder, and why auto-deny would be wrong.
- [ ] Defend D1010 deny at medium: signature is valid evidence under Rule 3; initials matching is weak, so not high.
- [ ] Show a new case live via `case --json`, including one with missing tracking.
- [ ] Explain what changes if they say "treat left-at-door as confirmed delivery": one rule line and one config flag, and which four verdicts flip.
- [ ] Know your thresholds (`STALL_DAYS=7`, `PATTERN_MIN=3`) and why they are configurable rather than tuned.
