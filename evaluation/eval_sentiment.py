"""Sentiment model bake-off: how well does each candidate label positive / neutral / negative text?

Test sets (downloaded into evaluation/data/sentiment/, never committed):
  tweets  cardiffnlp/tweet_sentiment_multilingual, test split, 870 tweets per language, balanced 290/290/290
          (negative / neutral / positive), CC-BY-3.0 + Twitter terms. Languages: en ar fr de hi it pt es.
          The Hindi part is ROMANISED Hindi (Hinglish written in Latin letters), not Devanagari.
  indic   mteb/IndicSentiment (AI4Bharat IndicXTREME), test split, 1,000 product reviews per language, CC0-1.0.
          Two labels only (positive / negative), so it is scored two ways: 3-way (a "neutral" answer is wrong)
          and polar (only the model's positive vs negative probabilities are compared).
          Languages: as bn bd(Bodo) gu hi kn ml mr or pa ta te ur, plus "en" = the English source review.

Neither test set is listed among the training sources of either candidate (checked 2026-12-07: lxyuan was trained on
tyqiangz/multilingual-sentiments, clapAI on clapAI/MultiLingualSentiment; see RESULTS.md, "Sentiment").

    python evaluation/eval_sentiment.py --download
    python evaluation/eval_sentiment.py --model lxyuan/distilbert-base-multilingual-cased-sentiments-student
    python evaluation/eval_sentiment.py --compare            # paired bootstrap of every model pair on every set

Predictions are saved to evaluation/runs/sentiment/<set>__<lang>__<model>.jsonl (gold, probabilities, text id).
"""
import argparse
import gzip
import json
import random
import time
import urllib.request
from pathlib import Path

import numpy as np

from common import use_console_utf8

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "sentiment"
RUNS = HERE / "runs" / "sentiment"
LABELS = ("negative", "neutral", "positive")

TWEET_LANGS = {"en": "english", "ar": "arabic", "fr": "french", "de": "german", "hi": "hindi",
               "it": "italian", "pt": "portuguese", "es": "spanish"}
TWEET_URL = "https://huggingface.co/datasets/cardiffnlp/tweet_sentiment_multilingual/resolve/main/data/{}/test.jsonl"
INDIC_LANGS = ["as", "bn", "bd", "gu", "hi", "kn", "ml", "mr", "or", "pa", "ta", "te", "ur"]
INDIC_URL = "https://huggingface.co/datasets/mteb/IndicSentiment/resolve/main/test/{}.jsonl.gz"

DEFAULT_MODELS = {
    "lxyuan": ("lxyuan/distilbert-base-multilingual-cased-sentiments-student", "cf991100d706c13c0a080c097134c05b7f436c45"),
    "clapai": ("clapAI/modernBERT-base-multilingual-sentiment", "baa7f26fee4eca5aec35538caa5fdda7b86d83c6"),
}


def fetch(url: str) -> bytes:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        except Exception:
            if attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))


def download():
    DATA.mkdir(parents=True, exist_ok=True)
    for lang, name in TWEET_LANGS.items():
        rows = []
        for i, line in enumerate(fetch(TWEET_URL.format(name)).decode("utf-8").splitlines()):
            if line.strip():
                r = json.loads(line)
                rows.append({"id": i, "text": r["text"], "gold": LABELS[int(r["label"])]})
        write(DATA / f"tweets__{lang}.jsonl", rows)
    english = None
    for lang in INDIC_LANGS:
        rows, en_rows = [], []
        for i, line in enumerate(gzip.decompress(fetch(INDIC_URL.format(lang))).decode("utf-8").splitlines()):
            if not line.strip():
                continue
            r = json.loads(line)
            gold = (r.get("LABEL") or "").strip().lower()
            if gold not in ("positive", "negative") or not (r.get("INDIC REVIEW") or "").strip():
                continue
            rows.append({"id": i, "text": r["INDIC REVIEW"].strip(), "gold": gold})
            en_rows.append({"id": i, "text": (r.get("ENGLISH REVIEW") or "").strip(), "gold": gold})
        write(DATA / f"indic__{lang}.jsonl", rows)
        english = english or [r for r in en_rows if r["text"]]   # the same English reviews behind every language
    write(DATA / "indic__en.jsonl", english)


def write(path: Path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"  {path.name}: {len(rows)} rows")


def read(path: Path):
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


def run_model(model_id: str, revision: str, batch: int, max_len: int, only=None, limit=None):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(model_id, revision=revision)
    model = AutoModelForSequenceClassification.from_pretrained(model_id, revision=revision).eval()
    idx = {LABELS.index(model.config.id2label[i].lower()): i for i in range(model.config.num_labels)}  # ours -> model's
    tag = model_id.split("/")[-1]
    RUNS.mkdir(parents=True, exist_ok=True)
    for path in sorted(DATA.glob("*.jsonl")):
        if only and not any(o in path.stem for o in only):
            continue
        rows = read(path)[:limit] if limit else read(path)
        t0 = time.perf_counter()
        out = []
        with torch.inference_mode():
            for s in range(0, len(rows), batch):
                chunk = rows[s:s + batch]
                enc = tok([r["text"] for r in chunk], truncation=True, max_length=max_len, padding=True, return_tensors="pt")
                probs = torch.softmax(model(**enc).logits, dim=-1).numpy()
                for r, p in zip(chunk, probs):
                    out.append({"id": r["id"], "gold": r["gold"], "probs": [round(float(p[idx[k]]), 5) for k in range(3)]})
        secs = time.perf_counter() - t0
        dest = RUNS / f"{path.stem}__{tag}.jsonl"
        write(dest, out)
        print(f"    {1000 * secs / len(rows):.1f} ms/text")


def scores(rows):
    """accuracy, macro-F1 over the gold classes present, polar accuracy (positive vs negative only) and neutral share."""
    gold = np.array([LABELS.index(r["gold"]) for r in rows])
    probs = np.array([r["probs"] for r in rows])
    pred = probs.argmax(1)
    classes = sorted(set(gold.tolist()))
    f1s = []
    for c in classes:
        tp = int(((pred == c) & (gold == c)).sum())
        fp = int(((pred == c) & (gold != c)).sum())
        fn = int(((pred != c) & (gold == c)).sum())
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    polar = np.where(probs[:, 2] >= probs[:, 0], 2, 0)
    pol_mask = gold != 1
    return {"n": len(rows), "acc": float((pred == gold).mean()), "macro_f1": float(np.mean(f1s)),
            "polar_acc": float((polar[pol_mask] == gold[pol_mask]).mean()) if pol_mask.any() else float("nan"),
            "neutral_share": float((pred == 1).mean())}


def ci(rows, key, resamples=1000, seed=0):
    rng = random.Random(seed)
    vals = sorted(scores([rows[rng.randrange(len(rows))] for _ in rows])[key] for _ in range(resamples))
    return vals[int(0.025 * resamples)], vals[int(0.975 * resamples) - 1]


def load_runs(paired: bool):
    """{(set, lang): {model: rows}}; with paired=True every model keeps only the texts that all models of that set have (a --limit run)."""
    runs = {}
    for p in sorted(RUNS.glob("*.jsonl")):
        dset, lang, model = p.stem.split("__")
        runs.setdefault((dset, lang), {})[model] = read(p)
    if paired:
        for per in runs.values():
            common = set.intersection(*({r["id"] for r in rows} for rows in per.values()))
            for m in per:
                per[m] = [r for r in per[m] if r["id"] in common]
    return runs


def report(paired: bool):
    runs = load_runs(paired)
    models = sorted({m for v in runs.values() for m in v})
    for dset, key in (("tweets", "macro_f1"), ("indic", "polar_acc")):
        print(f"\n## {dset}: {key} (95% CI) | acc 3-way | neutral share")
        print("| lang | " + " | ".join(models) + " |")
        print("|---|" + "---|" * len(models))
        for (d, lang), per in sorted(runs.items()):
            if d != dset:
                continue
            cells = []
            for m in models:
                if m not in per:
                    cells.append("-")
                    continue
                s = scores(per[m])
                lo, hi = ci(per[m], key, resamples=300)
                cells.append(f"{s[key]:.3f} ({lo:.3f}-{hi:.3f}) | {s['acc']:.3f} | {s['neutral_share']:.2f} | {s['n']}")
            print(f"| {lang} | " + " | ".join(cells) + " |")


def compare(resamples=1000, seed=0):
    runs = load_runs(paired=True)
    for (dset, lang), per in sorted(runs.items()):
        ms = sorted(per)
        key = "macro_f1" if dset == "tweets" else "polar_acc"
        for i in range(len(ms)):
            for j in range(i + 1, len(ms)):
                a, b = per[ms[i]], per[ms[j]]
                if [r["id"] for r in a] != [r["id"] for r in b]:
                    print(f"{dset}/{lang}: {ms[i]} vs {ms[j]} not paired, skipped")
                    continue
                rng = random.Random(seed)
                diffs = []
                for _ in range(resamples):
                    pick = [rng.randrange(len(a)) for _ in a]
                    diffs.append(scores([a[k] for k in pick])[key] - scores([b[k] for k in pick])[key])
                diffs.sort()
                lo, hi = diffs[int(0.025 * resamples)], diffs[int(0.975 * resamples) - 1]
                d = scores(a)[key] - scores(b)[key]
                verdict = ms[i] if lo > 0 else ms[j] if hi < 0 else "tie"
                print(f"{dset}/{lang} {key}: {ms[i]} - {ms[j]} = {d:+.3f} (95% CI {lo:+.3f} .. {hi:+.3f}) -> {verdict}")


# Labels the app shows next to a sentiment result (backend/sentiment.py, language_note). The score is polar accuracy (positive vs
# negative; chance = 0.50). "stable" needs a three-label test set and a native-speaker check, which no language has yet.
BETA_MIN, BETA_CI_LOW, MIN_TEXTS = 0.65, 0.60, 150
# Test sets a model was trained on (exact-text overlap check, 2026-12-07; RESULTS.md "Sentiment"): never used as evidence for it.
SEEN_IN_TRAINING = {"modernBERT-base-multilingual-sentiment": {"tweets"}}   # 762-868 of the 870 tweets per language


def measured(model_tag: str) -> dict:
    """The 'measured' block of backend/sentiment_models.json for one model, from its saved runs (reviews preferred over tweets)."""
    out = {}
    for dset in ("tweets", "indic"):                     # indic second, so a review result replaces a tweet result for the same language
        if dset in SEEN_IN_TRAINING.get(model_tag, ()):
            continue
        for p in sorted(RUNS.glob(f"{dset}__*__{model_tag}.jsonl")):
            lang = p.stem.split("__")[1]
            rows = read(p)
            s = scores(rows)
            lo, hi = ci(rows, "polar_acc", resamples=1000)
            n = sum(1 for r in rows if r["gold"] != "neutral")
            ok = s["polar_acc"] >= BETA_MIN and lo >= BETA_CI_LOW and n >= MIN_TEXTS
            entry = {"status": "beta" if ok else "experimental", "score": round(s["polar_acc"], 3), "ci95": [round(lo, 3), round(hi, 3)],
                     "texts": n, "test": "IndicSentiment reviews" if dset == "indic" else "tweet_sentiment_multilingual tweets"}
            if dset == "tweets":
                entry["macro_f1_3_labels"] = round(s["macro_f1"], 3)
            out[lang] = entry
    return dict(sorted(out.items()))


def main():
    use_console_utf8()
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--model", help="Hugging Face model id, or a short name: " + ", ".join(DEFAULT_MODELS))
    ap.add_argument("--revision", default=None)
    ap.add_argument("--only", nargs="*", help="run only test files whose name contains one of these, e.g. tweets__hi")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=256)
    ap.add_argument("--limit", type=int, help="only the first N texts of each test file")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--paired", action="store_true", help="report only on texts that every model has")
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--measured", metavar="MODEL_FILE_TAG", help="print the registry 'measured' block for a model, e.g. "
                    "distilbert-base-multilingual-cased-sentiments-student")
    a = ap.parse_args()
    if a.download:
        download()
    if a.model:
        model_id, rev = DEFAULT_MODELS.get(a.model, (a.model, None))
        run_model(model_id, a.revision or rev, a.batch, a.max_len, a.only, a.limit)
    if a.report:
        report(a.paired)
    if a.compare:
        compare()
    if a.measured:
        print(json.dumps(measured(a.measured), indent=2))


if __name__ == "__main__":
    main()
