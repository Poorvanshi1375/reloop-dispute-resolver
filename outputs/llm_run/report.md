# Dispute verdicts

20 disputes: 8 refund, 4 deny, 8 escalate.
Confidence: 11 high, 7 medium, 2 low. High-priority reviews: 5.

| Order | Verdict | Confidence | Rule | Flags | Reason |
| --- | --- | --- | --- | --- | --- |
| D1001 | deny | high | R3 | llm_answer_rejected | Buyer's own message on or after the delivery date confirms receipt and names the item; the later non-receipt claim contradicts it |
| D1002 | refund | high | R2 | - | Seller acknowledged a fulfilment or listing error in chat |
| D1003 | escalate | medium | R4 | buyer_pattern, carrier_pattern | Carrier shows delivered without a signature; the buyer denies receipt and nothing in chat confirms it. Rule 6: buyer quick_flip99 has 4 non_receipt disputes in this data; 5 non-receipt disputes are unsigned SwiftShip drop-offs; reason to look closer, not to change the verdict |
| D1004 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |
| D1005 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |
| D1006 | escalate | medium | R4 | - | Not-as-described claim with no seller acknowledgement or settlement in chat. The seller disputes the claim. |
| D1007 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |
| D1008 | escalate | medium | R4 | buyer_pattern, carrier_pattern | Carrier shows delivered without a signature; the buyer denies receipt and nothing in chat confirms it. Rule 6: buyer quick_flip99 has 4 non_receipt disputes in this data; 5 non-receipt disputes are unsigned SwiftShip drop-offs; reason to look closer, not to change the verdict |
| D1009 | escalate | low | R3-conflict | conflicting_buyer_statements | Buyer confirmed receiving the item, then retracted it with an explanation (a different package); delivery cannot be confirmed either way |
| D1010 | deny | medium | R3 | - | Carrier recorded a signature (S.KAPOOR) consistent with the buyer handle sam_k; the buyer says someone else signed, and matching initials argue against that but cannot rule it out |
| D1011 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |
| D1012 | refund | high | R1 | - | Tracking shows the carrier never picked the package up |
| D1013 | escalate | medium | R4 | buyer_pattern, carrier_pattern | Carrier shows delivered without a signature; the buyer denies receipt and nothing in chat confirms it. Rule 6: buyer quick_flip99 has 4 non_receipt disputes in this data; 5 non-receipt disputes are unsigned SwiftShip drop-offs; reason to look closer, not to change the verdict |
| D1014 | escalate | high | R4 | - | Authenticity cannot be settled from chat or tracking; needs an authenticator. The seller disputes the claim. |
| D1015 | escalate | low | R1-address | address_timing_unknown, carrier_pattern | Seller agreed to change the delivery address on 2025-01-30, but the carrier delivered to the address on file at ship time and the ship date is unknown, so it is unclear whether the change came before shipping; leans refund if it did. Rule 6: 5 non-receipt disputes are unsigned SwiftShip drop-offs; reason to look closer, not to change the verdict |
| D1016 | deny | medium | R5 | rule_conflict:R2_vs_R5 | Buyer accepted the remedy the seller offered in chat (quoted below); no refund beyond what was already agreed |
| D1017 | escalate | medium | R4 | buyer_pattern, carrier_pattern | Carrier shows delivered without a signature; the buyer denies receipt and nothing in chat confirms it. Rule 6: buyer quick_flip99 has 4 non_receipt disputes in this data; 5 non-receipt disputes are unsigned SwiftShip drop-offs; reason to look closer, not to change the verdict |
| D1018 | deny | high | R3 | - | Buyer's own message on or after the delivery date confirms receipt and names the item; the later non-receipt claim contradicts it |
| D1019 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |
| D1020 | refund | high | R5 | - | Seller already agreed to a full refund in chat; the parties settled this themselves |

## Evidence and missing information

### D1001: deny (high, R3)

- [2025-01-05] Buyer: "just got the camera, looks great!"
- [2025-01-07] Buyer: "wait, actually I never received this order, I need a refund"
- tracking (ParcelEx): Delivered, delivered 2025-01-05, no signature, notes 'left at front door'

### D1002: refund (high, R2)

- [2025-01-08] Seller: "oh no, I think I mixed up your order with another black/grey pair, so sorry"

### D1003: escalate (medium, R4)

- tracking (SwiftShip): Delivered, delivered 2025-01-07, no signature, notes 'left at door no signature'
- [2025-01-08] Buyer: "never got this, need a refund"
- Missing: delivery_photo_or_gps

### D1004: refund (high, R5)

- [2025-01-09] Seller: "so sorry - our listing says DOA damage is covered, refunding now"

### D1005: refund (high, R5)

- [2025-01-12] Seller: "yeah it looks stuck at the hub, I'll refund you"

### D1006: escalate (medium, R4)

- tracking (ParcelEx): Delivered, delivered 2025-01-11, no signature, notes 'left at door'
- [2025-01-13] Seller: "it was one small scuff on the underside when I checked it before shipping, not sure what happened after that"
- Missing: buyer_photos, pre_ship_condition_record

### D1007: refund (high, R5)

- [2025-01-14] Seller: "ugh, I mislabeled the box, that's on me - refund coming"

### D1008: escalate (medium, R4)

- tracking (SwiftShip): Delivered, delivered 2025-01-18, no signature, notes 'left at door no signature'
- [2025-01-19] Buyer: "never received this, please refund"
- Missing: delivery_photo_or_gps

### D1009: escalate (low, R3-conflict)

- [2025-01-19] Buyer: "oh never mind, found it!"
- [2025-01-20] Buyer: "actually I need to reopen this - I think I mixed this up with a different package, I still haven't gotten the needle"
- tracking (ParcelEx): Delivered, delivered 2025-01-17, no signature, notes 'left at door'
- Missing: delivery_photo_or_gps

### D1010: deny (medium, R3)

- tracking (ParcelEx): Delivered, delivered 2025-01-19, signed by S.KAPOOR, notes 'signed by recipient'
- [2025-01-21] Buyer: "I never got this, someone else must have signed for it"

### D1011: refund (high, R5)

- [2025-01-22] Seller: "yeah that packaging was too thin, I've switched to rigid mailers since, refunding you"

### D1012: refund (high, R1)

- tracking (ParcelEx): Label Created, last scan 2025-01-13, no signature, notes 'never picked up by carrier - no scans after label creation'

### D1013: escalate (medium, R4)

- tracking (SwiftShip): Delivered, delivered 2025-02-01, no signature, notes 'left at door no signature'
- [2025-02-02] Buyer: "never received, refund please"
- Missing: delivery_photo_or_gps

### D1014: escalate (high, R4)

- tracking (ParcelEx): Delivered, delivered 2025-02-01, signed by C.M., notes 'signed by recipient'
- [2025-02-03] Seller: "I got it from a reputable wholesaler, I believe it's genuine, though I don't have a receipt to show"
- Missing: authentication, seller_proof_of_purchase

### D1015: escalate (low, R1-address)

- [2025-01-30] Buyer: "hey can you ship this to my PO box instead?"
- [2025-01-30] Seller: "sure thing, updated the shipping address on the order"
- tracking (SwiftShip): Delivered, delivered 2025-02-03, no signature, notes 'left at door no signature - delivered to street address on file at ship time'
- Missing: ship_date, label_address

### D1016: deny (medium, R5)

- [2025-02-06] Seller: "no problem, want a partial refund for the mix-up or an exchange?"
- [2025-02-06] Buyer: "partial refund is fine, thanks"

### D1017: escalate (medium, R4)

- tracking (SwiftShip): Delivered, delivered 2025-02-13, no signature, notes 'left at door no signature'
- [2025-02-14] Buyer: "never received, need refund"
- Missing: delivery_photo_or_gps

### D1018: deny (high, R3)

- [2025-02-13] Buyer: "love the jacket!"
- [2025-02-16] Buyer: "actually I never received this jacket, need a refund"
- tracking (ParcelEx): Delivered, delivered 2025-02-10, signed by O.DAVIS, notes 'signed by recipient'

### D1019: refund (high, R5)

- [2025-02-17] Seller: "ok, that's a real fault then - refunding you"

### D1020: refund (high, R5)

- [2025-02-18] Seller: "ah shoot, grabbed the wrong one off the shelf - refunding you, and keep this one too"
