"""Sentiment analysis: is a text (and each of its sentences) positive, neutral or negative?

The text is split into sentences with the same rule the Annotate screen uses (frontend/src/utils/entityEdit.ts, splitSentences),
every sentence is classified by one multilingual model, and the overall result is the average of the sentence probabilities,
weighted by sentence length. "mixed" says that the text has at least one clearly positive AND one clearly negative sentence:
the overall label of such a text is an average and can hide both.

Which model is used comes from sentiment_models.json ('routes'; "*" = every language), or from SENTIMENT_MODEL (a registry name,
a Hugging Face id or a local folder). Every model returns the same three labels. Results are cached per sentence (result_cache).
Pure functions (split_sentences, aggregate) need no model and are tested on their own.
"""
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import result_cache

logger = logging.getLogger(__name__)

LABELS = ("negative", "neutral", "positive")
# A sentence ends after . ! ? । ॥ 。 ！ ？ (followed by white space or the end) or at a line break: the same rule as the frontend.
SENTENCE_END = re.compile(r"[.!?।॥。！？]+(?=\s|$)|\n+")
MIXED_MIN = 0.6           # a sentence counts as clearly positive / negative for "mixed" at this probability or more
MAX_TOKENS = 256          # longer sentences are cut to this many tokens (the rest is not read)
REGISTRY_FILE = Path(__file__).resolve().parent / "sentiment_models.json"


# ── Pure logic ───────────────────────────────────────────

def split_sentences(text: str) -> List[dict]:
    """[{start, end, text}] for every non-empty sentence; start/end are character offsets into `text`, white space trimmed."""
    spans, start = [], 0
    for m in SENTENCE_END.finditer(text):
        spans.append((start, m.end()))
        start = m.end()
    spans.append((start, len(text)))
    out = []
    for a, b in spans:
        piece = text[a:b]
        lead = len(piece) - len(piece.lstrip())
        a, b = a + lead, a + len(piece.rstrip())
        if b > a and any(ch.isalnum() for ch in text[a:b]):     # a lone "..." or "\n" is not a sentence
            out.append({"start": a, "end": b, "text": text[a:b]})
    return out


def label_of(probs: Sequence[float]) -> str:
    return LABELS[max(range(3), key=lambda i: probs[i])]


def aggregate(sentences: List[dict]) -> dict:
    """Overall result from sentences that carry 'probs' [negative, neutral, positive]: length-weighted mean of the probabilities."""
    if not sentences:
        return {"label": "neutral", "score": 0.0, "probs": [0.0, 1.0, 0.0], "mixed": False}
    weights = [max(1, s["end"] - s["start"]) for s in sentences]
    total = float(sum(weights))
    probs = [round(sum(w * s["probs"][i] for w, s in zip(weights, sentences)) / total, 4) for i in range(3)]
    mixed = any(s["probs"][2] >= MIXED_MIN for s in sentences) and any(s["probs"][0] >= MIXED_MIN for s in sentences)
    label = label_of(probs)
    return {"label": label, "score": probs[LABELS.index(label)], "probs": probs, "mixed": mixed}


def validate_stored(raw) -> Optional[dict]:
    """Check a sentiment result a client wants to save (possibly corrected by hand). Returns a clean copy or raises ValueError."""
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValueError("sentiment must be valid JSON.")
    if not isinstance(raw, dict):
        raise ValueError("sentiment must be a JSON object.")
    overall = raw.get("overall")
    if not isinstance(overall, dict) or overall.get("label") not in LABELS:
        raise ValueError(f"sentiment.overall.label must be one of {', '.join(LABELS)}.")
    clean = {"overall": _clean_part(overall), "sentences": [], "model": str(raw.get("model") or "")[:200]}
    sentences = raw.get("sentences") or []
    if not isinstance(sentences, list) or len(sentences) > 5000:
        raise ValueError("sentiment.sentences must be a list (at most 5,000).")
    for s in sentences:
        if not isinstance(s, dict) or s.get("label") not in LABELS:
            raise ValueError(f"Every sentence needs a label: {', '.join(LABELS)}.")
        try:
            start, end = int(s["start"]), int(s["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Every sentence needs whole-number start and end offsets.")
        if start < 0 or end <= start:
            raise ValueError("A sentence's end must be after its start.")
        clean["sentences"].append({"start": start, "end": end, **_clean_part(s)})
    return clean


def _clean_part(part: dict) -> dict:
    out = {"label": part["label"], "manual": bool(part.get("manual"))}
    for key in ("score",):
        if isinstance(part.get(key), (int, float)):
            out[key] = round(float(part[key]), 4)
    probs = part.get("probs")
    if isinstance(probs, list) and len(probs) == 3 and all(isinstance(p, (int, float)) for p in probs):
        out["probs"] = [round(float(p), 4) for p in probs]
    if "mixed" in part:
        out["mixed"] = bool(part.get("mixed"))
    return out


# ── Model registry ───────────────────────────────────────

def load_registry(path: Path = REGISTRY_FILE) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for name, entry in data.get("models", {}).items():
        if not entry.get("source"):
            raise ValueError(f"sentiment model {name!r} has no 'source'")
    return data


def model_for(lang: Optional[str], registry: dict) -> dict:
    """{'name', 'source', 'revision', ...} of the model to use for `lang`. SENTIMENT_MODEL (name, Hub id or folder) overrides the routes."""
    models, routes = registry.get("models", {}), registry.get("routes", {})
    choice = os.getenv("SENTIMENT_MODEL", "").strip() or routes.get(lang or "", "") or routes.get("*", "")
    if choice in models:
        return {"name": choice, **models[choice]}
    if not choice:
        raise RuntimeError("No sentiment model is configured (sentiment_models.json 'routes' or SENTIMENT_MODEL).")
    return {"name": choice, "source": choice}             # a Hub id or a local folder that is not in the registry


def language_note(lang: Optional[str], entry: dict) -> Optional[str]:
    """A warning for the user when the model was not measured (or measured weak) in this language."""
    measured = entry.get("measured", {})
    if not lang or lang not in measured:
        return "Sentiment has not been measured for this language: treat the result as a hint."
    m = measured[lang]
    if m.get("status") == "experimental":
        return (f"Sentiment in this language is experimental: in our test it was right for {round(100 * m.get('score', 0))}% of clearly "
                f"positive or negative texts (50% = guessing). Check every label.")
    return None                                           # beta: the panel's general caution is enough


# ── Running a model ──────────────────────────────────────

class Classifier:
    """One loaded model. classify() takes sentences and returns [negative, neutral, positive] probabilities for each."""

    def __init__(self, source: str, revision: Optional[str] = None):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self._torch = torch
        self.source, self.revision = source, revision
        self.tokenizer = AutoTokenizer.from_pretrained(source, revision=revision)
        self.model = AutoModelForSequenceClassification.from_pretrained(source, revision=revision).eval()
        names = {i: str(n).lower() for i, n in self.model.config.id2label.items()}
        if sorted(names.values()) != sorted(LABELS):
            raise ValueError(f"{source} has the labels {sorted(names.values())}, not {list(LABELS)}")
        self.order = [next(i for i, n in names.items() if n == want) for want in LABELS]   # model column of each of our labels

    def classify(self, texts: List[str], batch: int = 16) -> List[List[float]]:
        out = []
        with self._torch.inference_mode():
            for s in range(0, len(texts), batch):
                enc = self.tokenizer(texts[s:s + batch], truncation=True, max_length=MAX_TOKENS, padding=True, return_tensors="pt")
                probs = self._torch.softmax(self.model(**enc).logits, dim=-1).tolist()
                out.extend([round(p[i], 4) for i in self.order] for p in probs)
        return out


_loaded: dict = {}                    # registry name -> Classifier (one model normally; a second only if a language is routed elsewhere)
_load_lock = threading.Lock()
_registry_cache: dict = {}


def registry() -> dict:
    path = Path(os.getenv("SENTIMENT_MODELS_FILE", "") or REGISTRY_FILE)
    if path not in _registry_cache:
        _registry_cache[path] = load_registry(path)
    return _registry_cache[path]


def get_classifier(entry: dict) -> "Classifier":
    name = entry["name"]
    if name in _loaded:
        return _loaded[name]
    with _load_lock:
        if name not in _loaded:
            logger.info(f"Loading sentiment model {entry['source']} …")
            _loaded[name] = Classifier(entry["source"], entry.get("revision"))
            logger.info("Sentiment model loaded.")
    return _loaded[name]


def loaded() -> List[str]:
    return list(_loaded)


def analyze(text: str, lang: Optional[str] = None, classify: Optional[Callable] = None, model_id: Optional[str] = None) -> dict:
    """Overall + per-sentence sentiment of `text`. `classify` (sentences -> probabilities) is for tests; normally the configured model."""
    entry = None
    if classify is None:
        entry = model_for(lang, registry())
        classify = get_classifier(entry).classify
        model_id = f"{entry['source']}@{entry.get('revision') or 'latest'}"
    sentences = split_sentences(text)
    probs: List[Optional[list]] = [None] * len(sentences)
    keys = [result_cache.make_key("sentiment", model_id, s["text"]) for s in sentences] if model_id else [None] * len(sentences)
    todo = []
    for i, key in enumerate(keys):
        hit = result_cache.get_json(key) if key else None
        if isinstance(hit, list) and len(hit) == 3:
            probs[i] = hit
        else:
            todo.append(i)
    if todo:
        fresh = classify([sentences[i]["text"] for i in todo])
        for i, p in zip(todo, fresh):
            probs[i] = [round(float(x), 4) for x in p]
            if keys[i]:
                result_cache.put_json(keys[i], probs[i])
    out_sentences = []
    for s, p in zip(sentences, probs):
        label = label_of(p)
        out_sentences.append({"start": s["start"], "end": s["end"], "label": label, "score": p[LABELS.index(label)], "probs": p})
    result = {"overall": aggregate(out_sentences), "sentences": out_sentences, "model": model_id or "test"}
    if entry is not None:
        note = language_note(lang, entry)
        if note:
            result["note"] = note
    return result
