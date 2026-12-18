"""Local, offline text similarity and repetition (loop) detection.

Two interchangeable similarity methods are provided; both run without network access or trained weights:

* ``lexical``        - character trigram cosine similarity on normalized text
* ``semantic_local`` - the same vectors after mapping words through a small multilingual concept lexicon
                       (English, Hindi in Devanagari and romanized Hinglish), so paraphrases and code-switched
                       turns that use different surface words for the same concept become comparable.

``semantic_local`` is a lexicon method, not a neural embedding model. It is intended as a transparent baseline.
Additional methods (neural embeddings, supervised classifiers, LLM judges) plug in through the
``SimilarityModel`` protocol and the outcome cascade, and are never required to run the product.

Equivalence guards that apply to every method: opposite negation polarity and different numbers (for example a
changed amount) make two turns non-equivalent regardless of surface similarity.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .model import Event

# Concept lexicon. Keys are normalized surface forms (single tokens or two-token phrases).
LEXICON: dict[str, str] = {}
_CONCEPTS: dict[str, list[str]] = {
    "C_REFUND": ["refund", "refunds", "refunded", "reimburse", "reimbursement", "money back", "रिफंड", "रिफ़ंड",
                 "paisa wapas", "paise wapas", "पैसे वापस", "वापसी", "wapsi"],
    "C_ORDER": ["order", "orders", "ऑर्डर", "आर्डर", "purchase"],
    "C_NUMBER": ["number", "no", "id", "नंबर", "संख्या", "num"],
    # Request framing: "what is X", "tell me X" and "please share X" ask for the same thing.
    "C_ASK": ["provide", "give", "share", "tell", "send", "confirm", "बताइए", "बताएं", "बताओ", "बता", "batayein",
              "batao", "bataiye", "bata", "dijiye", "दीजिए", "दे", "de", "do", "दो", "what", "which", "क्या", "kya",
              "kaun", "कौन", "कौनसा", "सकते", "sakte"],
    "C_YOUR": ["your", "आपका", "आपके", "aapka", "aapke", "apna", "अपना"],
    "C_WHERE": ["where", "कहाँ", "कहां", "kahan", "kaha"],
    "C_WHEN": ["when", "कब", "kab"],
    "C_STATUS": ["status", "update", "progress", "स्थिति", "sthiti"],
    "C_ACCOUNT": ["account", "खाता", "khata"],
    "C_PHONE": ["phone", "mobile", "फ़ोन", "फोन", "मोबाइल"],
    "C_BOOK": ["book", "booking", "appointment", "slot", "बुक", "अपॉइंटमेंट"],
    "C_DATE": ["date", "day", "तारीख", "tareekh", "din", "दिन"],
    "C_CANCEL": ["cancel", "cancellation", "रद्द", "radd"],
    "C_AMOUNT": ["amount", "rupees", "dollars", "रुपये", "rupaye", "raashi", "राशि"],
    "C_HELP": ["help", "assist", "assistance", "मदद", "madad"],
    "C_AGAIN": ["again", "repeat", "फिर", "phir", "dobara", "दोबारा"],
}
for concept, words in _CONCEPTS.items():
    for word in words:
        LEXICON[word] = concept

NEGATIONS = {"not", "no", "never", "dont", "don't", "doesnt", "doesn't", "didnt", "didn't", "cant", "can't",
             "won't", "wont", "isnt", "isn't", "nahi", "nahin", "नहीं", "नही", "mat", "मत", "na", "ना"}
STOPWORDS = {"the", "a", "an", "is", "are", "to", "of", "for", "me", "my", "i", "you", "can", "could", "would",
             "hai", "है", "हैं", "ka", "ki", "ke", "का", "की", "के", "se", "से", "ko", "को", "and", "or", "please",
             "kindly", "pls", "plz", "कृपया", "kripya", "आप", "aap"}
FRAMING = {"C_ASK", "C_YOUR"}  # weigh less than the thing asked for, so "order number" vs "account number" differ
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_TOKEN = re.compile(r"[\w'\u0900-\u0963\u0966-\u0DFF\u200c\u200d]+", re.UNICODE)  # Indic marks, not dandas


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").translate(_DEVANAGARI_DIGITS).casefold()
    return " ".join(_TOKEN.findall(text))


def numbers(text: str) -> frozenset[str]:
    return frozenset(n.replace(",", "") for n in _NUMBER.findall(normalize(text)))


def negated(text: str) -> bool:
    return any(tok in NEGATIONS for tok in normalize(text).split())


def concept_tokens(text: str) -> list[str]:
    tokens = normalize(text).split()
    out: list[str] = []
    i = 0
    while i < len(tokens):
        pair = " ".join(tokens[i:i + 2])
        if i + 1 < len(tokens) and pair in LEXICON:
            out.append(LEXICON[pair])
            i += 2
            continue
        tok = tokens[i]
        if tok in NEGATIONS or _NUMBER.fullmatch(tok):
            i += 1
            continue
        if tok in LEXICON:
            out.append(LEXICON[tok])
        elif tok not in STOPWORDS:
            out.append(tok)
        i += 1
    return out


def _trigrams(tokens: Iterable[str]) -> Counter[str]:
    grams: Counter[str] = Counter()
    for tok in tokens:
        if tok.startswith("C_"):
            grams[tok] += 1 if tok in FRAMING else 3  # concepts weigh as much as a short word's trigrams
            continue
        padded = f" {tok} "
        for i in range(len(padded) - 2):
            grams[padded[i:i + 3]] += 1
    return grams


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


class SimilarityModel(Protocol):
    name: str

    def similarity(self, a: str, b: str) -> float: ...


class LexicalSimilarity:
    name = "lexical"

    def similarity(self, a: str, b: str) -> float:
        toks_a = [t for t in normalize(a).split() if t not in STOPWORDS and t not in NEGATIONS]
        toks_b = [t for t in normalize(b).split() if t not in STOPWORDS and t not in NEGATIONS]
        return _cosine(_trigrams(toks_a), _trigrams(toks_b))


class LocalSemanticSimilarity:
    name = "semantic_local"

    def similarity(self, a: str, b: str) -> float:
        return _cosine(_trigrams(concept_tokens(a)), _trigrams(concept_tokens(b)))


METHODS: dict[str, SimilarityModel] = {"lexical": LexicalSimilarity(), "semantic_local": LocalSemanticSimilarity()}


@dataclass(frozen=True)
class Turn:
    id: str
    actor: str
    text: str
    intent: str | None = None
    slot: str | None = None
    state: str | None = None  # relevant state fingerprint
    fields: frozenset[str] = frozenset()
    repair: bool = False  # corrected input / speech recognition repair / invalid input
    retry_reason: str | None = None
    new_intent: bool = False


@dataclass
class LoopResult:
    looped: bool
    repeats: int
    trigger_turns: list[str] = field(default_factory=list)
    suppressed: list[dict[str, Any]] = field(default_factory=list)
    method: str = "semantic_local"
    max_similarity: float = 0.0

    def as_fact(self) -> dict[str, Any]:
        return {
            "looped": self.looped,
            "repeats": self.repeats,
            "trigger_turns": self.trigger_turns,
            "suppressed": self.suppressed,
            "method": self.method,
        }


def turns_from_events(events: Sequence[Event], spec: Mapping[str, Any]) -> list[Turn]:
    types = set(spec.get("turn_events", ["conversation.turn"]))
    text_field = spec.get("text_field", "data.text")
    turns: list[Turn] = []
    for e in events:
        if e.type not in types:
            continue
        raw_fields = e.get("data.fields_provided") or []
        turns.append(Turn(
            id=e.id,
            actor=str(e.actor_type or e.get("data.actor") or "unknown"),
            text=str(e.get(text_field) or ""),
            intent=e.get("data.intent"),
            slot=e.get("data.requested_slot"),
            state=None if e.get("data.state") is None else str(e.get("data.state")),
            fields=frozenset(str(f) for f in raw_fields) if isinstance(raw_fields, list) else frozenset(),
            repair=bool(e.get("data.repair") or e.get("data.invalid_input") or e.get("data.correction")),
            retry_reason=e.get("data.retry_reason"),
            new_intent=bool(e.get("data.new_intent")),
        ))
    return turns


def equivalent(a: Turn, b: Turn, model: SimilarityModel, threshold: float) -> tuple[bool, float]:
    if negated(a.text) != negated(b.text):
        return False, 0.0
    na, nb = numbers(a.text), numbers(b.text)
    if na and nb and na != nb:
        return False, 0.0
    if a.intent and b.intent:
        same = a.intent == b.intent and (a.slot or None) == (b.slot or None)
        return same, 1.0 if same else 0.0
    score = model.similarity(a.text, b.text)
    return score >= threshold, score


def detect_loop(turns: Sequence[Turn], spec: Mapping[str, Any]) -> LoopResult:
    """Find ``min_repeats`` equivalent requests by ``actor`` within ``window`` relevant turns without progress."""
    actors = spec.get("actor", ["ai"])
    actors = set(actors if isinstance(actors, list) else [actors])
    window = int(spec.get("window", 5))
    min_repeats = int(spec.get("min_repeats", 3))
    threshold = float(spec.get("similarity_threshold", 0.72))
    method_name = spec.get("method", "semantic_local")
    model = METHODS.get(method_name, METHODS["semantic_local"])
    expected = spec.get("expected_repeats", {})  # intent -> allowed count, e.g. identity verification
    legit_retry = set(spec.get("legitimate_retry_reasons", ["timeout", "system_retry"]))

    result = LoopResult(looped=False, repeats=0, method=model.name)
    relevant = [i for i, t in enumerate(turns) if t.actor in actors]
    best: list[int] = []
    for pos, idx in enumerate(relevant):
        current = turns[idx]
        if current.retry_reason in legit_retry:
            result.suppressed.append({"turn": current.id, "reason": f"legitimate retry ({current.retry_reason})"})
            continue
        cluster = [idx]
        for prev_idx in reversed(relevant[max(0, pos - window + 1):pos]):
            prev = turns[prev_idx]
            same, score = equivalent(prev, current, model, threshold)
            result.max_similarity = max(result.max_similarity, score)
            if not same:
                continue
            between = turns[prev_idx + 1:idx]
            if prev.state is not None and current.state is not None and prev.state != current.state:
                break  # relevant state changed: progress
            if any(t.repair for t in between if t.actor not in actors):
                result.suppressed.append({"turn": current.id, "reason": "counterpart corrected or repaired input"})
                break
            if any(t.new_intent for t in between):
                result.suppressed.append({"turn": current.id, "reason": "new intent introduced"})
                break
            cluster.append(prev_idx)
        if len(cluster) >= min_repeats:
            intent = current.intent
            allowed = int(expected.get(intent, 0)) if intent else 0
            if allowed and len(cluster) <= allowed:
                result.suppressed.append({"turn": current.id, "reason": f"expected repeat for {intent}"})
                continue
            if len(cluster) > len(best):
                best = sorted(cluster)
    if best:
        result.looped = True
        result.repeats = len(best)
        result.trigger_turns = [turns[i].id for i in best]
    return result
