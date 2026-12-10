# How AI was used

## In building the tool

**The design came first.** Before any code, the design was argued out as a written debate, kept in [docs/DESIGN.md](docs/DESIGN.md). It covers:
- the overall method
- whether to trust LLM output
- how to read the guidelines
- history patterns
- unseen cases
- scope

The spec in that document fixed the architecture, the rule order, the expected verdict for each of the 20 cases and the 22 adversarial cases.

**Then Claude Code built it in eight phases, followed by review rounds** (a rehearsal on new disputes, a live LLM run, and a final check). Each change was tested and committed separately (see `git log`).

**What I checked rather than took on trust:**
- **The 20 expected verdicts:** checked against the guidelines and the raw data (dates, signers, carriers, the quick_flip99 / SwiftShip counts) before any rules were written. *[Candidate to confirm: personally reviewed all 20 labels.]*
- **The offline extractor:** its facts for all 20 chats were compared with answers worked out by hand before the tests were written.
- **Guards that must be able to fail:** it was confirmed that the hard-coding check would catch a planted handle and the copied prompt text described below, and that the random-input generator reaches every decision path.

**Mistakes the AI made that were caught:**
- An early setup step quietly cut the design document from 379 to 270 lines, dropping sections the later phases needed. It was restored from the original.
- The first LLM prompt used sentences copied from the 20 sample chats as its examples. That would have made LLM mode look better on these cases than on new ones. A test now fails if any six-word run from the sample chats appears in the source, and the examples were rewritten.
- Rehearsing five new disputes exposed two misreadings, a drop-off note in the signature field and an "arrived empty" claim. Both were fixed in general code, not for those cases.
- The spec called for "temperature 0", but Claude Opus 5.5 rejects that setting (Gemini runs at temperature 0). Repeatable answers come from a disk cache in both cases.
- A clean install into a fresh environment pulled a newer major version of the `anthropic` SDK, which broke the tests. It is now pinned to the major version the code was tested against.
- The project budget allows no paid API, so a second provider was added: Google's free Gemini tier. Its SDK calls were checked against the installed SDK itself, not written from memory, because the documentation pages left key details out.
- One commit recorded a half-applied change, because piping the test output through another command hid a failing run from the commit step. It was repaired in the next commit, and commits are now made only when the test run itself passes.

## Inside the tool

**Which LLM:** Google Gemini on its free tier (`gemini-3.5-flash-lite`) by default, or Claude if a paid key is available. Both providers get the same prompt and the same checks.

**What the LLM is allowed to do:**
- It only fills the same 13 facts the offline extractor produces, plus an optional guess at the dispute category (used only when the keyword map finds none).
- It never produces a verdict. Every verdict comes from `rules.py`, which anyone can read.
- A "yes" counts only if its quote is found in a message from the right speaker. Otherwise it becomes "unknown" and is flagged.
- Its answers must also fit the policy's own definitions (a bare denial is not a retraction, a question does not confirm receipt, an offer is not a refund); answers that don't are dropped and flagged.
- The offline extractor runs alongside it on every case, and a verified fact from either one counts. If a verdict rests on a fact only the AI found, it is capped at medium confidence and flagged, and a deny on such a fact escalates instead: a buyer is never denied on an AI reading alone.

**What is and isn't proven:**
- The offline mode reproduces all 20 expected verdicts with no network.
- LLM mode is tested for both providers with fake clients and hand-written responses.
- A live run on the free Gemini tier answered all 20 sample disputes, with every quote verified, and the final verdicts match offline mode on all 20. The first version of the merge rule let one Gemini misreading (D1001: a bare "never received" read as a retraction) turn a deny into an escalation; the definition checks were added in response, and the same cached answers now give the right verdict. Claude mode has not been run live.
