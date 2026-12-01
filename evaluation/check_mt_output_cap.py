"""Does the output limit of the offline translator (backend/local_translator.py, _max_new_tokens) change translations?

Paired check on the same WMT24++ segments as eval_translation.py (seed 0), same code and models; only the limit differs:
    cap   the app's limit: min(400, max(64, 2.5 x input tokens of the longest text in the batch))
    400   the earlier fixed limit
Every segment is translated with `cap` while the number of generation steps of each batch is counted. A batch that stops before its
limit cannot have been changed by it, so the 400 run is only done for segments where a batch reached the limit. `--full` runs
both for every segment, which checks that assumption.

Each finished segment is saved at once in evaluation/runs/ (git-ignored), so a run can be stopped and continued with the same command.
A changed limit or model needs new files: delete the old mt_cap__* files first.

Usage (from the project root):
    python evaluation/check_mt_output_cap.py --langs hi,fr --minutes 9        # stops cleanly after 9 minutes; repeat to continue
    python evaluation/check_mt_output_cap.py --langs hi --reverse             # X -> English (the human translation is the input)
    python evaluation/check_mt_output_cap.py --langs fr --full
    python evaluation/check_mt_output_cap.py --langs hi,fr --report           # only print the tables
"""
import argparse
import json
import os
import sys
import time

from common import DATA, load_backend, use_console_utf8
from eval_translation import BLEU_TOKENIZER, load_segments

RUNS = DATA.parent / "runs"
OLD_LIMIT = 400


def run_file(lang, reverse, full):
    name = f"{lang}-en" if reverse else f"en-{lang}"
    return RUNS / f"mt_cap__{name}{'__full' if full else ''}.jsonl"


def read_rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def install_counter(lt, batches):
    """Record input length, limit and generation steps of every batch. The added processor returns the scores unchanged."""
    from transformers import LogitsProcessor, LogitsProcessorList

    class Counter(LogitsProcessor):
        steps = 0

        def __call__(self, input_ids, scores):
            self.steps += 1
            return scores

    original_init = lt._Engine.__init__

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        generate = self.model.generate

        def counted(**kw):
            counter = Counter()
            out = generate(**kw, logits_processor=LogitsProcessorList([counter]))
            batches.append({"input_tokens": int(kw["input_ids"].shape[1]), "limit": int(kw["max_new_tokens"]), "steps": counter.steps})
            return out

        self.model.generate = counted

    lt._Engine.__init__ = init


def translate(app, batches, src, tgt, text):
    batches.clear()
    start = time.time()
    out = app.perform_translation(src, tgt, text)
    return {"text": out, "seconds": round(time.time() - start, 2), "batches": [dict(b) for b in batches]}


def run(app, batches, lang, args, deadline):
    lt = app.local_translator
    current_limit = lt._max_new_tokens
    path = run_file(lang, args.reverse, args.full)
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {r["i"] for r in read_rows(path)}
    src, tgt = (lang, "en") if args.reverse else ("en", lang)
    for i, seg in enumerate(load_segments(lang, args.n)):
        if i in done:
            continue
        if time.time() > deadline:
            return False
        text, ref = (seg["target"], seg["source"]) if args.reverse else (seg["source"], seg["target"])
        cap = translate(app, batches, src, tgt, text)
        hit = any(b["steps"] >= b["limit"] for b in cap["batches"])
        old = None
        if hit or args.full:
            lt._max_new_tokens = lambda input_ids: OLD_LIMIT
            try:
                old = translate(app, batches, src, tgt, text)
            finally:
                lt._max_new_tokens = current_limit
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"i": i, "source": text, "reference": ref, "hit": hit, "cap": cap, "old": old}, ensure_ascii=False) + "\n")
        done.add(i)
        if len(done) % 10 == 0:
            print(f"  {src}->{tgt}: {len(done)}/{args.n}  ({time.strftime('%H:%M:%S')})", flush=True)
    return True


def report(langs, args):
    import sacrebleu
    print("\n| direction | segments | reached the limit | output differs | chrF++ with 400 | chrF++ with cap | BLEU with 400 | BLEU with cap | chars/s (cap) | highest steps / input tokens |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    details = []
    for lang in langs:
        rows = sorted((r for r in read_rows(run_file(lang, args.reverse, args.full)) if r["i"] < args.n), key=lambda r: r["i"])
        if not rows:
            continue
        name = f"{lang}->en" if args.reverse else f"en->{lang}"
        refs = [r["reference"] for r in rows]
        cap = [r["cap"]["text"] for r in rows]
        old = [(r["old"] or r["cap"])["text"] for r in rows]
        tok = "13a" if args.reverse else BLEU_TOKENIZER.get(lang, "13a")

        def chrf(h):
            return sacrebleu.corpus_chrf(h, [refs], word_order=2).score

        def bleu(h):
            return sacrebleu.corpus_bleu(h, [refs], tokenize=tok).score

        hits = sum(r["hit"] for r in rows)
        differ = [r for r, a, b in zip(rows, cap, old) if a != b]
        speed = sum(len(r["source"]) for r in rows) / max(sum(r["cap"]["seconds"] for r in rows), 1e-9)
        ratio = max(b["steps"] / b["input_tokens"] for r in rows for b in r["cap"]["batches"])
        print(f"| {name} | {len(rows)} | {hits} | {len(differ)} | {chrf(old):.1f} | {chrf(cap):.1f} | {bleu(old):.1f} | {bleu(cap):.1f} | {speed:.0f} | {ratio:.2f} |")
        if args.full:
            bad = [r["i"] for r in differ if not r["hit"]]
            print(f"<!-- {name}: segments that did not reach the limit but differ (must be none): {bad} -->")
        for r in differ:
            s = [sacrebleu.sentence_chrf(r[k]["text"], [r["reference"]], word_order=2).score for k in ("old", "cap")]
            details.append((name, r, s))
    for name, r, (s_old, s_cap) in details:
        print(f"\n{name} segment {r['i']}: chrF++ 400={s_old:.1f} cap={s_cap:.1f}; batches with cap: {r['cap']['batches']}; with 400: {r['old']['batches']}")
        for label, value in (("source", r["source"]), ("reference", r["reference"]), ("400", r["old"]["text"]), ("cap", r["cap"]["text"])):
            print(f"  {label} ({len(value)} chars): {value[:150]} ... {value[-100:]}" if len(value) > 260 else f"  {label} ({len(value)} chars): {value}")


def main():
    use_console_utf8()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--langs", default="hi")
    ap.add_argument("--n", type=int, default=40, help="segments per language")
    ap.add_argument("--reverse", action="store_true", help="translate X -> English instead of English -> X")
    ap.add_argument("--full", action="store_true", help="run both limits for every segment")
    ap.add_argument("--minutes", type=float, default=1e9, help="start no new segment after this many minutes")
    ap.add_argument("--report", action="store_true", help="only print the tables from the saved runs")
    args = ap.parse_args()
    langs = [x.strip() for x in args.langs.split(",") if x.strip()]
    finished = True
    if not args.report:
        deadline = time.time() + args.minutes * 60
        app = load_backend()
        os.environ["TRANSLATION_PROVIDERS"] = "local"            # exactly one provider: no hidden fallback
        batches = []
        install_counter(app.local_translator, batches)
        finished = all(run(app, batches, lang, args, deadline) for lang in langs)
        print("ALL DONE" if finished else "TIME LIMIT REACHED: run the same command again to continue", flush=True)
    report(langs, args)
    sys.exit(0 if finished else 3)


if __name__ == "__main__":
    main()
