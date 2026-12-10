# Approach and results

## Approach

**Read the facts, then let rules decide.** The chat is read into 13 fixed yes / no / unknown facts, each with its supporting quote. Ordered Python rules, one per ReLoop guideline, then turn those facts and the tracking record into a verdict. Every verdict names the rule that decided it and quotes its evidence.

- **Why not have an LLM decide:** its answers can change from run to run, it can't easily be defended line by line, and with no network it gives nothing.
- **Why not keywords alone:** they break on new wording, which is what unseen cases test. An optional LLM reads the chat, and its facts only count if the quote is found word for word in the chat. An offline extractor reproduces all 20 verdicts without it.
- **Guidelines applied in order:** Rule 5 (settled in chat) runs first as a gate, then Rules 1 to 4. Rule 6 (history) only adds flags.

## Results on the 20 disputes

- **Verdicts:** 8 refund, 4 deny, 8 escalate.
- **Confidence:** 11 high, 7 medium, 2 low.
- **History:** Rule 6 marks 5 escalations high-priority.
- **Full table:** [outputs/sample_run/report.md](outputs/sample_run/report.md).
- **Checks:**
  - 22 adversarial cases written from the spec
  - random-input tests
  - five rehearsal disputes not in any fixture
  - a live run with the free Gemini model reading the chats, which gives the same 20 verdicts ([outputs/llm_run/](outputs/llm_run/report.md))

## Where a simple rule gets it wrong

- **The buyer's own earlier message outweighs a later "never received".** D1001: "just got the camera" on delivery day. D1018: "love the jacket!" three days after a signed delivery. A later bare denial is the dispute itself, not a retraction.
- **"Delivered" or a signature doesn't matter when the claim isn't about delivery.** D1002, D1007, D1014 and D1019 are about the wrong item, fit, authenticity or a fault.
- **Order matters.** D1009: "found it!" followed by "I mixed this up with a different package" is a conflict, so it escalates; it is not a confirmation.
- **The rule's wording versus its intent:**
  - D1015 was delivered to "the address on file at ship time", but the seller had agreed to a new address beforehand.
  - D1016: Rule 2 (seller error) comes before Rule 5 in the list, but the parties had already settled.
- **A suspicious pattern can have an innocent cause.** quick_flip99 has four non-receipt claims, but all four are unsigned SwiftShip drop-offs; a carrier problem explains them equally well. They are escalated with flags, not denied.
- **Found while rehearsing new cases:**
  - A signature field holding "LEFT AT DOOR" was first read as a mismatching signature.
  - An "arrived empty" claim matched no category.
  - Both are now handled in general code.

## Least confident

- **D1009 (escalate, low):** the buyer confirmed receipt, then retracted with an explanation; nothing independent breaks the tie.
- **D1015 (escalate, low):** it turns on whether the address change came before shipping, and there is no ship date.
- **D1010 (deny, medium):** the signature S.KAPOOR plausibly matches the buyer sam_k, but matching initials is weak evidence and the buyer says someone else signed.
- **D1016 (deny, medium):** the deny means "no more than the partial refund already agreed". It is flagged `rule_conflict:R2_vs_R5` because the seller's mix-up would otherwise be a Rule 2 refund.
- **quick_flip99, D1003 / D1008 / D1013 / D1017 (escalate, medium, high priority):** unsigned "left at door" with no admission is not confirmed delivery under Rule 3. The pattern is a reason to look closer, not to deny.

## What the data can't resolve

- **D1015:** the ship date and the address printed on the label.
- **Damage, condition and authenticity (D1006, D1014):** photos and an authentication.
- **Unsigned drop-offs:** a carrier delivery photo or GPS.
- **D1010:** the signer's verified identity.
- **The guidelines themselves:** they have no explicit rule for damage, counterfeit claims or how late a dispute may be filed, so these escalate.

## Assumptions to know

- **Signed delivery:** where the spec says "medium-high" confidence for a matching signature, the tool uses high.
- **Unreadable evidence:**
  - A signature that can't be compared escalates.
  - A receipt message with no date doesn't count as receipt.
- **Settlements:** a reopened settlement no longer settles.
- **Dates:** `05/01/2025` is read as 5 January (configurable).
- **Thresholds:** `STALL_DAYS` = 7 and `PATTERN_MIN` = 3 are configurable, not tuned on these 20.
- **AI mode:** a verified fact from either reader counts, AI answers must fit the policy's definitions, and a verdict resting on a fact only the AI found is capped at medium confidence; a deny on such a fact escalates instead.

## Hardest part, and what data would help most

The hardest part was deciding when the buyer's own words outweigh the carrier record, and what to do when they contradict each other. The data that would most improve the tool:
- ship date and label address
- carrier delivery photos or GPS
- photos attached to disputes
- verified signer names
- past dispute outcomes per buyer, seller and carrier
- guideline coverage for damage, counterfeit and late claims
