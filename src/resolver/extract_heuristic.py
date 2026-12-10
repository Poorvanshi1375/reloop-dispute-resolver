"""Offline, deterministic chat fact extractor: lexicons, clause-scoped negation and message order."""

import re
from dataclasses import dataclass
from typing import Callable, Optional

from .models import Fact, Facts, FactValue, Message, Order, SpeakerRole

SOURCE = "heuristic"
NEGATION_WINDOW = 3

BUYER, SELLER = SpeakerRole.BUYER, SpeakerRole.SELLER

NEGATORS = frozenset(
    "not no never nothing nobody without nor cannot can't cant don't dont doesn't doesnt didn't didnt "
    "haven't havent hasn't hasnt hadn't isn't isnt wasn't wasnt aren't weren't won't wont wouldn't "
    "couldn't shouldn't ain't".split()
)
# Words that make a receipt verb hypothetical ("will let you know if it arrives").
HYPOTHETICAL = frozenset("if once until unless will hope hoping waiting expect expecting supposed should whether".split())

# Fixed phrases whose negation word negates nothing.
_SET_PHRASES = (
    (re.compile(r"\bnever ?mind\b"), "nevermind"),
    (re.compile(r"\bno problem\b"), "noproblem"),
    (re.compile(r"\bno worries\b"), "noworries"),
    (re.compile(r"\bno big deal\b"), "nobigdeal"),
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CLAUSE_SPLIT = re.compile(r"\s*(?:[,;:…]|\.{3}|(?<=\s)[-–—](?=\s))\s*")
_TOKEN = re.compile(r"[a-z0-9']+")


def _compile(*patterns: str) -> tuple[re.Pattern, ...]:
    return tuple(re.compile(p) for p in patterns)


_NOT_GOODS = (
    r"(?!\s+(?:a\s+|an\s+|the\s+|your\s+|my\s+|his\s+|her\s+)?"
    r"(?:message|reply|response|email|e-mail|refund|money|update|tracking|photo|picture|note|offer|label|text|"
    r"notification|answer|call|confirmation)s?\b)"
)
RECEIPT = _compile(
    rf"\b(?:got|gotten|received|recieved)\b{_NOT_GOODS}",
    r"\barrived\b",
    r"\bfound (?:it|them|the|my)\b",
    r"\b(?:it|they|package|parcel|order|box) came\b",
    r"\bcame (?:today|yesterday|this|in the|through)\b",
    r"\b(?:showed|turned) up\b",
    r"\bpicked (?:it|them) up\b",
    r"\bin hand\b",
    r"\blove (?:it|the|this|these|them|my)\b",
    r"\blooks? (?:great|good|amazing|perfect|awesome)\b",
    r"\bworks? (?:great|perfectly|fine|well)\b",
    r"\bfits? (?:perfectly|great|well|nicely)\b",
)
_ACKNOWLEDGEMENT = re.compile(r"(?:(?:ok|okay|alright|ah|oh|ahh)\s+)?got it")
RECEIPT_VERBS = _compile(
    r"\b(?:got|gotten|get|received|receive|recieved|arrived|arrive|come|came|delivered)\b",
    r"\b(?:showed|show|turned|turn) up\b",
)
NON_RECEIPT = _compile(
    r"\b(?:don't|dont|do not|didn't|didnt|did not|can't|cant|cannot|couldn't) (?:see|find|locate) "
    r"(?:it|them|the|my|a|any)\b",
    r"\bwhere(?:'s| is) (?:my|the|it)\b",
    r"\b(?:package|parcel|item|order|it) (?:is |was )?(?:missing|lost|stolen)\b",
)
RETRACTION = _compile(
    r"\bmix(?:ed)?\s+(?:\w+\s+){0,3}up\b",
    r"\bmix-?up\b",
    r"\b(?:different|another|other|wrong|someone else's|someone elses|neighbou?r's) "
    r"(?:package|parcel|order|box|delivery|item|shipment)\b",
    r"\b(?:wasn't|was not|isn't|is not|not) (?:mine|my (?:package|parcel|order))\b",
    r"\bbelong(?:s|ed)? to (?:my )?(?:neighbou?r|someone|somebody|another)\b",
    r"\bthought it was\b",
    r"\bi was wrong\b",
    r"\bspoke too soon\b",
)
# Self-attributing admissions count even inside a question ("discount for my mix-up?").
SELLER_ADMITS_ANYWHERE = _compile(
    r"\bmix(?:ed)?\s+(?:\w+\s+){0,3}up\b",
    r"\bmix-?up\b",
    r"\bmy (?:bad|mistake|fault|error)\b",
    r"\bour (?:mistake|fault|error|bad)\b",
    r"\b(?:that's|thats|that is|it's|its) on (?:me|us)\b",
    r"\bi messed up\b",
)
SELLER_ADMITS_STATEMENT = _compile(
    r"\bmis-?label(?:l)?ed\b",
    r"\bmis-?(?:packed|shipped|sent|picked)\b",
    r"\b(?:sent|shipped|packed|grabbed|picked|pulled|gave|mailed|posted) (?:you )?(?:the |a )?wrong\b",
    r"\bwrong (?:one|item|size|colou?r|colou?rway|model|variant|version|product)\b",
    r"\bpackag(?:ing|ed) (?:was|were|is) (?:too |really |very )?(?:thin|weak|poor|bad|insufficient|inadequate|flimsy)\b",
    r"\b(?:didn't|did not) pack (?:it )?(?:well|properly|securely|enough)\b",
    r"\bpoorly packed\b",
    r"\b(?:real|genuine|confirmed|actual) (?:fault|defect)\b",
    r"\b(?:is|it's|its) (?:defective|faulty)\b",
    r"\byou'?re (?:right|correct)\b",
)
SELLER_DISPUTES = _compile(
    r"\b(?:was|were|it's|its|is) (?:fine|perfect|working|intact|undamaged|in (?:perfect|great|good) "
    r"(?:condition|shape))\b.{0,30}\b(?:when|before) (?:i |we |it )?(?:shipped|sent|packed|mailed|posted|checked|left)",
    r"\bchecked it before (?:shipping|sending)\b",
    r"\b(?:definitely|certainly|was) (?:in there|in the box|inside|packed|included)\b.{0,30}\b(?:when|before) "
    r"(?:it|i|we) (?:left|shipped|sent|sealed)",
    r"\bi packed it (?:myself|personally)\b",
    r"\b(?:believe|know|sure|guarantee) (?:that )?(?:it'?s|it is|this is) (?:genuine|authentic|real|legit)\b",
    r"\b(?:it'?s|it is|this is) (?:100% )?(?:genuine|authentic|legit)\b",
    r"\btracking (?:shows|says|confirms|showed) (?:it (?:was |as )?delivered|delivered|a signature|signed)",
    r"\bsignature at your address\b",
    r"\bnot sure what happened\b",
    r"\b(?:not|isn't|wasn't) my (?:fault|problem|responsibility)\b",
    r"\b(?:i|we) (?:disagree|don't agree)\b",
    r"\b(?:exactly |was )(?:as )?(?:described|listed|pictured)\b",
    r"\b(?:i|we) (?:shipped|sent|packed) (?:the )?(?:correct|right) (?:item|one|size|colou?r)\b",
    r"\bnothing wrong with\b",
)
GRANT = _compile(
    r"\brefunding\b",
    r"\brefund(?:ed)? (?:is |will be |has been )?(?:coming|on (?:its|the) way|sent|issued|processed|done|complete)\b",
    r"\b(?:i'll|ill|i will|i've|ive|i have|we'll|we will|we've|we have|will|gonna|going to|let me) "
    r"(?:go ahead and |just )?(?:fully )?refund",
    r"\brefunded\b",
    r"\b(?:issued|issuing|sent|sending|processed|processing|initiated|started) (?:a |the |your |you a )?(?:full )?refund\b",
)
OFFER_MARKERS = _compile(
    r"\bpartial",
    r"\b(?:if|once|after|when|as soon as) you\b",
    r"\b(?:would you like|do you want|want a|how about|can i offer|could offer|can offer|happy to|i can do|"
    r"i could do|open to)\b",
)
REMEDY = _compile(
    r"\bpartial(?:ly)? refund",
    r"\bexchange\b",
    r"\breplace(?:ment)?\b",
    r"\b(?:send|ship|mail) (?:you )?(?:a |another |the (?:right|correct)|a new)\b",
    r"\bkeep (?:it|the item|this one|them|the)\b",
    r"\bdiscount\b",
    r"\b(?:return|prepaid) label\b",
    r"\bstore credit\b",
)
ACCEPT = _compile(
    r"\b(?:is|sounds|that's|thats|that is|works?|seems) (?:fine|good|great|ok|okay|perfect|fair|reasonable)\b",
    r"^(?:ok|okay|sure|yes|yeah|yep|deal|fine|perfect|great)\b",
    r"\b(?:i'll|ill|i will|i'd|id|i would|let's|lets) (?:take|go with|do|like|prefer|accept)\b",
    r"\bi accept\b",
    r"\bgo ahead\b",
    r"\bagreed?\b",
    r"\byes,? please\b",
    r"\b(?:that|this) works\b",
    r"\bworks for me\b",
    r"\bhappy with (?:that|the|a|it)\b",
    r"\b(?:partial refund|exchange|replacement|discount|store credit) please\b",
)
REOPEN = _compile(
    r"\bactually\b.*\b(?:refund|want|need|return|reopen|not|isn't|unhappy)\b",
    r"\bfull refund\b",
    r"\breopen",
    r"\b(?:not|no longer|isn't|is not|wasn't) (?:ok|okay|fine|happy|satisfied|enough|acceptable)\b",
    r"\bchanged? my mind\b",
    r"\bon second thought",
    r"\b(?:want|need|demand) (?:a |my |the )?(?:full |complete |whole )?(?:refund|money back|return)\b",
    r"\bstill (?:want|need)\b",
    r"\bescalat",
)
ADDRESS_REQUEST = _compile(
    r"\b(?:ship|send|deliver|mail|post|redirect|reroute|forward)\b.{0,40}\bto (?:my |a |the )?"
    r"(?:new|different|other|po box|p\.o\. box|work|office|updated)",
    r"\b(?:ship|send|deliver|mail)\b.{0,40}\bto my\b",
    r"\b(?:change|update|correct|fix|edit)\b.{0,20}\baddress\b",
    r"\bnew address\b",
)
ADDRESS_CONFIRM = _compile(
    r"\b(?:updated|changed|corrected|edited|switched|fixed)\b.{0,25}\baddress\b",
    r"\baddress (?:is |has been |was )?(?:updated|changed|corrected)\b",
    r"\b(?:will|i'll|ill|we'll) (?:ship|send) (?:it )?to (?:the |your )?(?:new|po box|updated)\b",
)
ADDRESS_AGREE = re.compile(r"^(?:sure|ok|okay|done|will do|of course|yes|yep|absolutely|noproblem)\b")
ADDRESS_REFUSE = _compile(
    r"\balready (?:shipped|sent|left|went out)\b",
    r"\btoo late\b",
    r"\b(?:can't|cannot|unable to|couldn't) (?:change|update)\b",
)
OTHER_SIGNER = _compile(
    r"\bsomeone else\b.{0,30}\bsign",
    r"\b(?:didn't|did not|never) sign",
    r"\bwho signed\b",
    r"\b(?:isn't|is not|wasn't|was not|not) (?:my|me) (?:signature|name)\b",
    r"\b(?:signature|signed name) (?:isn't|is not|wasn't|was not) (?:mine|me)\b",
    r"\bforged\b",
    r"\b(?:don't|do not) know (?:who|that person|anyone named)\b",
)

_ITEM_STOPWORDS = frozenset(
    "the and for with lot set pack pair item new used vintage mini pro kit box case unknown".split()
)


@dataclass(frozen=True)
class _Sentence:
    order: int
    message: Message
    text: str
    clauses: tuple[str, ...]
    question: bool

    @property
    def role(self) -> SpeakerRole:
        return self.message.speaker_role


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'")
    for pattern, replacement in _SET_PHRASES:
        text = pattern.sub(replacement, text)
    return text


def _sentences(messages: list[Message]) -> list[_Sentence]:
    sentences = []
    for message in messages:
        for part in _SENTENCE_SPLIT.split(message.text.strip()):
            if not part:
                continue
            clauses = tuple(c.strip(" .!?\"'") for c in _CLAUSE_SPLIT.split(_normalize(part)))
            sentences.append(
                _Sentence(len(sentences), message, part, tuple(c for c in clauses if c), part.rstrip().endswith("?"))
            )
    return sentences


def _hit(patterns: tuple[re.Pattern, ...], clause: str, blockers: frozenset = frozenset()) -> bool:
    """True if a pattern matches with none of the blocker words in the few tokens before it."""
    for pattern in patterns:
        for match in pattern.finditer(clause):
            window = _TOKEN.findall(clause[: match.start()])[-NEGATION_WINDOW:]
            if not blockers.intersection(window):
                return True
    return False


def _negated(patterns: tuple[re.Pattern, ...], clause: str) -> bool:
    for pattern in patterns:
        for match in pattern.finditer(clause):
            if NEGATORS.intersection(_TOKEN.findall(clause[: match.start()])[-NEGATION_WINDOW:]):
                return True
    return False


def _any_clause(sentence: _Sentence, test: Callable[[str], bool]) -> bool:
    return any(test(clause) for clause in sentence.clauses)


def is_receipt_admission(s: _Sentence) -> bool:
    if s.question:
        return False
    return _any_clause(
        s,
        lambda c: not _ACKNOWLEDGEMENT.fullmatch(c) and _hit(RECEIPT, c, NEGATORS | HYPOTHETICAL),
    )


def is_non_receipt_claim(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _negated(RECEIPT_VERBS, c) or _hit(NON_RECEIPT, c))


def is_retraction(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(RETRACTION, c))


def is_seller_admission(s: _Sentence) -> bool:
    if _any_clause(s, lambda c: _hit(SELLER_ADMITS_ANYWHERE, c, NEGATORS)):
        return True
    return not s.question and _any_clause(s, lambda c: _hit(SELLER_ADMITS_STATEMENT, c, NEGATORS))


def is_seller_dispute(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(SELLER_DISPUTES, c))


def _has_offer_marker(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(OFFER_MARKERS, c))


def is_full_refund_grant(s: _Sentence) -> bool:
    if s.question or _has_offer_marker(s):
        return False
    return _any_clause(s, lambda c: _hit(GRANT, c, NEGATORS))


def is_remedy_offer(s: _Sentence) -> bool:
    if _any_clause(s, lambda c: _hit(REMEDY, c, NEGATORS)):
        return True
    mentions_refund = any("refund" in c for c in s.clauses)
    return mentions_refund and (s.question or _has_offer_marker(s))


def is_reopen(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(REOPEN, c))


def is_acceptance(s: _Sentence) -> bool:
    return not is_reopen(s) and _any_clause(s, lambda c: _hit(ACCEPT, c, NEGATORS))


def is_address_request(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(ADDRESS_REQUEST, c, NEGATORS))


def is_address_confirmation(s: _Sentence, follows_request: bool) -> bool:
    if _any_clause(s, lambda c: _hit(ADDRESS_REFUSE, c)):
        return False
    if _any_clause(s, lambda c: _hit(ADDRESS_CONFIRM, c, NEGATORS)):
        return True
    return follows_request and bool(s.clauses) and bool(ADDRESS_AGREE.match(s.clauses[0]))


def is_other_signer_allegation(s: _Sentence) -> bool:
    return _any_clause(s, lambda c: _hit(OTHER_SIGNER, c))


def item_tokens(item: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (item or "").lower())
    return [w for w in words if len(w) >= 3 and w not in _ITEM_STOPWORDS]


def mentions_item(text: str, item: str) -> bool:
    lowered = _normalize(text)
    for token in item_tokens(item):
        forms = {token}
        if token.endswith("es") and len(token) > 4:
            forms.add(token[:-2])
        if token.endswith("s") and len(token) > 3:
            forms.add(token[:-1])
        alternatives = "|".join(re.escape(f) for f in sorted(forms))
        if re.search(rf"\b(?:{alternatives})(?:e?s)?\b", lowered):
            return True
    return False


def _first(sentences, role, test, after: int = -1) -> Optional[_Sentence]:
    return next((s for s in sentences if s.role == role and s.order > after and test(s)), None)


def _last(sentences, role, test) -> Optional[_Sentence]:
    return next((s for s in reversed(sentences) if s.role == role and test(s)), None)


def _yes(sentence: _Sentence, quote: Optional[str] = None) -> Fact:
    return Fact(
        value=FactValue.YES,
        quote=quote or sentence.text,
        message_date=sentence.message.date,
        source=SOURCE,
    )


def _not_found(applies: bool) -> Fact:
    return Fact(value=FactValue.NO if applies else FactValue.UNKNOWN, source=SOURCE)


def _found(sentence: Optional[_Sentence], applies: bool) -> Fact:
    return _yes(sentence) if sentence else _not_found(applies)


def extract_facts(order: Order, messages: list[Message]) -> Facts:
    """A fact is yes (with a verbatim quote), no (the party spoke but never said it), or unknown."""
    sentences = _sentences(messages)
    buyer_spoke = any(m.speaker_role == BUYER for m in messages)
    seller_spoke = any(m.speaker_role == SELLER for m in messages)

    admission = _last(sentences, BUYER, is_receipt_admission)
    if admission:
        names_item = mentions_item(admission.message.text, order.item)
        quote = admission.text if mentions_item(admission.text, order.item) else admission.message.text
        receipt_names_item = _yes(admission, quote) if names_item else _not_found(True)
        retracted = _found(_first(sentences, BUYER, is_retraction, after=admission.order), True)
    else:
        receipt_names_item = retracted = _not_found(False)

    offer = _first(sentences, SELLER, is_remedy_offer)
    grant = _first(sentences, SELLER, is_full_refund_grant)
    acceptance = _first(sentences, BUYER, is_acceptance, after=offer.order) if offer else None
    anchor = acceptance or grant
    reopened = _first(sentences, BUYER, is_reopen, after=anchor.order) if anchor else None

    request = _first(sentences, BUYER, is_address_request)
    after_request = request.order if request else -1
    confirmation = _first(
        sentences,
        SELLER,
        lambda s: is_address_confirmation(s, follows_request=request is not None),
        after=after_request,
    )

    return Facts(
        order_id=order.order_id,
        buyer_confirmed_receipt=_found(admission, buyer_spoke),
        receipt_names_item=receipt_names_item,
        buyer_retracted_receipt=retracted,
        buyer_claims_non_receipt=_found(_first(sentences, BUYER, is_non_receipt_claim), buyer_spoke),
        seller_admits_error=_found(_first(sentences, SELLER, is_seller_admission), seller_spoke),
        seller_granted_full_refund=_found(grant, seller_spoke),
        remedy_offered=_found(offer, seller_spoke),
        buyer_accepted_remedy=_found(acceptance, offer is not None),
        buyer_reopened_after_remedy=_found(reopened, anchor is not None),
        seller_disputes_claim=_found(_first(sentences, SELLER, is_seller_dispute), seller_spoke),
        address_change_requested=_found(request, buyer_spoke),
        address_change_confirmed=_found(confirmation, seller_spoke),
        buyer_alleges_other_signer=_found(_first(sentences, BUYER, is_other_signer_allegation), buyer_spoke),
        extractor=SOURCE,
    )


def definition_conflict(fact: str, quote: str) -> Optional[str]:
    """Why `quote` cannot support `fact` under the policy's own definitions, or None if it can.

    Used to vet another reader's "yes" (the LLM's): it checks meaning the spec pins down, not wording.
    """
    sentences = _sentences([Message(order_id="", text=quote, raw=quote)])
    if not sentences:
        return None
    if fact == "buyer_retracted_receipt":
        if any(map(is_non_receipt_claim, sentences)) and not any(map(is_retraction, sentences)):
            return "a bare denial of receipt is not a retraction"
    elif fact == "buyer_confirmed_receipt":
        if all(s.question for s in sentences):
            return "a question does not confirm receipt"
        if any(map(is_non_receipt_claim, sentences)) and not any(map(is_receipt_admission, sentences)):
            return "the quote denies receipt"
    elif fact == "seller_granted_full_refund":
        if all(s.question or _has_offer_marker(s) for s in sentences):
            return "an offer, question or conditional refund is not a refund"
    elif fact == "buyer_accepted_remedy":
        if any(map(is_reopen, sentences)):
            return "the quote asks for more than the remedy"
    return None
