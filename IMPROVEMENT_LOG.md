# Improvement log: what we did, why, and what we got

This is the running record of the work done from `NER_Improvement_Plan_share.zip` (the improvement plan). It is
updated after every step. For each step it says **what** was done, **why**, **how**, the **result** (with real numbers
from `evaluation/`), and **which problem of the project it solves**. A workstream is only closed after the project
owner acknowledges it.

Machine used for every timing: AMD Ryzen 3 5300U, 4 physical cores / 8 threads, 7.3 GB RAM, Windows 11, CPU only.

| Workstream | Status |
|---|---|
| WS0 Benchmark harness | finished 2026-11-16 06:58, acknowledged |
| WS1 Quick wins | finished 2026-11-16, acknowledged |
| WS2 English NER | finished 2026-11-16 (step 2.6 not done), acknowledged |
| WS3 Hindi and other-language NER | finished 2026-11-17 except IndicNER (needs the owner's Hugging Face login), waiting for the owner's acknowledgement |
| WS4 Consistency sweep and rules | not started |
| WS5 Translation speed and quality | not started |
| WS6 Annotation features | not started |
| WS7 Robustness | not started |
| WS8 Release | not started |

---

## WS0. Benchmark harness

### Why this comes first
Until now every comparison in the project rested on 40 translation segments and 500 NER sentences, with timings taken
on a shared laptop (one run took 37 minutes). With that little data, differences under about 2 chrF++ or 0.03 F1 are
noise, and "faster" or "more accurate" were opinions. Every later decision in the plan (which English model, whether a
change helped, whether Japanese is fixed) needs a fair, repeatable measuring stick. WS0 builds it.

### Step 1. Freeze the test data (`evaluation/download_data.py`, `evaluation/data/MANIFEST.json`)
- **What:** downloads each NER test and dev split once and records, for every file, the number of sentences and its
  sha256 checksum in `MANIFEST.json`. `python download_data.py --verify` checks that nothing has changed.
- **Why:** a score only means something if it is measured on exactly the same sentences each time. Before this, files
  were cached but nothing proved they were unchanged, and runs used "the first 500" without saying so.
- **Result:** 11 files frozen. Test sets: WikiANN English 10,000 sentences, WikiANN Hindi 1,000, CoNLL-2003 3,453,
  WNUT-2017 1,287, BTC 2,000, FIN 305. Dev sets (used only for tuning, never for reporting): WikiANN en/hi, WNUT-2017,
  BTC, FIN. Splits are used in file order, never sampled at random.
- **Problem it solves:** results that cannot be reproduced.

### Step 2. Accuracy runner (`evaluation/run_all.py`)
- **What:** scores any model on the frozen sets and saves every prediction to `evaluation/runs/*.jsonl`. It reports
  strict entity F1 (type and both boundaries must match), partial-match F1 (right type, overlapping span), and F1 per
  type (PER, ORG, LOC). It refuses to run if a data file no longer matches the manifest. `--seqeval-check` recomputes
  the strict score with the independent `seqeval` library.
- **Why:** strict F1 alone hides *why* a model fails. The gap between strict and partial F1 shows how many errors are
  only boundary mistakes. Saved predictions let two runs be compared later without running the models again.
- **Check:** on 50 WNUT sentences our strict F1 was 0.727 and `seqeval` gave exactly 0.727, so the scoring is correct.
  Partial F1 was 0.848.
- **Problem it solves:** one number (F1) that could not be explained or re-compared.

### Step 3. Confidence intervals (`evaluation/bootstrap.py`)
- **What:** given two saved runs on the same sentences, resamples the sentences 1,000 times (the same resample for both
  systems) and reports the 95% interval of the F1 difference, plus a permutation test p-value for small sets such as FIN.
  System A wins only if the whole interval is above zero.
- **Why:** the plan's whole point is to stop trusting small differences. This tells us which differences are real.
- **Check:** comparing a run with itself gives a difference of +0.000 with interval [0, 0].
- **Problem it solves:** deciding between models on noise.

### Step 4. Error analysis (`evaluation/error_analysis.py`)
- **What:** writes a CSV with one row per gold or predicted entity, labelled `correct`, `missed`, `wrong_type`,
  `wrong_boundary` or `spurious`, plus `found_elsewhere_in_doc` (was the same text found correctly in another sentence).
- **Why:** the plan's lesson was that many "misses" are not misses at all but boundary or type errors, which are cheaper to
  fix. The last column predicts how much the document-level sweep (WS4) can recover before we build it.
- **Check:** on the 50-sentence sample, 75% of entities were correct, 4 of the 8 errors were boundary errors, 3 misses
  and 1 wrong type.
- **Problem it solves:** not knowing *what kind* of mistakes the model makes.

### Step 5. Latency runner (`evaluation/bench_latency.py`) and Pareto plot (`evaluation/pareto.py`)
- **What:** times the app's real NER path (chunking, model, clean-up) on fixed short, medium and long texts with warm-up,
  fixed CPU threads, p50 and p95 times, characters per second, peak memory, model size on disk and cold-start time, at
  batch 1 (interactive) and 32 (documents). `pareto.py` plots F1 against p95 latency and marks the models that are
  not beaten on both.
- **Why:** "roberta-large is 3 to 4 times slower" came from timings on a busy laptop. The mentor's decision should rest on
  a clean speed-versus-accuracy plot.
- **Problem it solves:** the speed-versus-accuracy deadlock had no clean speed numbers.

### Results of WS0

**1. Acceptance test (reproduce the old numbers, first 500 sentences, bert-base-NER, tolerance +-0.01): passed.**

| Test set | Earlier report | Harness | Difference |
|---|---|---|---|
| WikiANN | 0.557 | 0.550 | 0.007 |
| WNUT-2017 | 0.592 | 0.583 | 0.009 |
| BTC | 0.396 | 0.396 | 0.000 |
| FIN | 0.175 | 0.175 | 0.000 |
| BTC, roberta-large | 0.582 | 0.582 | 0.000 |

**2. The harness corrected an earlier number.** On the full test sets the current model scores:

| Test set | Sentences | Strict F1 [95% CI] | Partial F1 | PER / ORG / LOC |
|---|---|---|---|---|
| WNUT-2017 | 1,287 | **0.493** [0.459, 0.525] | 0.535 | 0.614 / 0.305 / 0.531 |
| BTC | 2,000 | 0.401 [0.382, 0.422] | 0.430 | 0.342 / 0.380 / 0.610 |
| FIN | 305 | 0.175 [0.127, 0.225] | 0.270 | 0.186 / 0.127 / 0.327 |

The first 500 WNUT-2017 sentences were easier than the whole set (0.583 versus 0.493), so every earlier WNUT-2017
number (0.592, 0.617, 0.657) was too high. The README line was corrected; only bert-base has been re-run on the full
set, so bert-large and roberta-large still need re-running. WikiANN was not run in full (10,000 sentences, about
16 minutes, silver labels); only its first 500 are scored.

**3. What the model's mistakes really are** (share of gold entities):

| Test set | Correct | Missed | Wrong type | Wrong boundary | Spurious predictions |
|---|---|---|---|---|---|
| BTC | 29% | **61%** | 8% | 2% | 268 |
| WNUT-2017 | 49% | 37% | 10% | 4% | 265 |
| FIN | 21% | 26% | **40%** | 13% | 190 |

Twitter is a real recall problem (the model never sees 61% of entities). Financial text is mostly a *type* problem,
which the earlier reports described wrongly as "misses most entities". On FIN, 57% of the not-found entities were
found correctly elsewhere in the set (3% on BTC and WNUT-2017, which are unrelated single tweets). That is a hint,
not a measurement, that a document-level sweep (WS4) can help financial documents.

**4. Is roberta-large really better on Twitter?** Yes: on BTC (500 sentences) it beats bert-base by +0.186 F1,
95% CI [+0.156, +0.219], permutation p = 0.0002.

**5. First clean speed numbers** (PyTorch fp32, 4 threads, 30 timed calls, 1 repeat; plan asks for 100 calls and 3
repeats, so treat as steady to about +-10%):

| Model | Input | p50 | p95 | Speed | Peak RAM |
|---|---|---|---|---|---|
| bert-base-NER (0.43 GB, cold start 15 s) | ~200 chars | 230 ms | 378 ms | 1,076 chars/s | 0.88 GB |
| bert-base-NER | ~2,000 chars | 1,437 ms | 1,858 ms | 1,364 chars/s | 0.91 GB |
| roberta-large (1.42 GB, cold start 17.5 s) | ~200 chars | 906 ms | 1,643 ms | 262 chars/s | 1.75 GB |
| roberta-large | ~2,000 chars | 4,776 ms | 6,371 ms | 405 chars/s | 1.46 GB |

roberta-large is about 3.3 to 3.5 times slower, which confirms the earlier "3 to 4 times" claim with clean timings.
Batch size 32 changed nothing for texts of at most three chunks; long documents are not yet timed.

**6. Pareto plot** (`evaluation/pareto.png`): on BTC both models are on the frontier. roberta-large buys +0.19 F1 for
about 3.4 times the latency. Nothing is faster *and* better yet, which is exactly the gap WS1 (ONNX INT8) and WS2
(distilled student) aim to close.

### Problems met in WS0 and how they were fixed
- A small 50-sentence check overwrote the saved 500-sentence BTC run. Fix: run files now carry the sentence count in
  their name (`..__n500.jsonl`), so a smaller run can no longer replace a bigger one.
- `bench_latency.py` could only time the app's own model. Fix: it now swaps in any model id.
- Timestamps in my progress messages were at first typed from memory, not read from the clock. Corrected; every stamp
  now comes from the system clock.

### Not done in WS0 (honest list)
- Latency repeated only once, with 30 calls; the long-text size (20,000 chars) was not timed.
- WikiANN not run in full; bert-large and roberta-large not re-run on the full WNUT-2017 and FIN sets.
- Hindi test sets are frozen in the manifest but not scored (that is WS3).
- The error CSV for the sweep estimate treats a whole test set as one "document".

### Problem it solves for the project
Before WS0 the project could not say which model was better, by how much, or whether a change helped; one headline
number was wrong by 0.1. Now every number comes with a sample size, an interval, a saved prediction file and (for
speed) the hardware. This is the measuring stick that WS1 to WS8 will be judged against.

---

## WS1. Quick wins

Hardware for every number: AMD Ryzen 3 5300U (4 cores / 8 threads), 7.9 GB RAM, CPU only, Windows 11, Python 3.14, torch 2.11,
transformers 4.57.6. Full tables are in `evaluation/RESULTS.md` (section "WS1").

### Step 1. Offline English to Japanese
- **Diagnosis (confirmed in code and model cards):** `local_translator.py` loaded `Helsinki-NLP/opus-mt-en-jap`. `jap` is ISO 639-3 Jaruara, not Japanese,
  and the model card reports a single test set, `bible-uedin.en.jap`. This explains the unrelated output (chrF++ 4.4).
- **Change:** default `Helsinki-NLP/opus-tatoeba-en-ja` (Apache-2.0, 155 MB); `LOCAL_MT_JA_MODEL` overrides it.
- **Result (same 40 WMT24++ segments, beam 2):** chrF++ 4.4 -> **17.9**, BLEU (char) 2.6 -> 19.9. Bake-off with `evaluation/bakeoff_translation.py`: fugumt-en-ja 16.4 / 20.6,
  with 1 of 40 outputs flagged suspect (length ratio < 0.4 or > 2.5 against the reference) against 5 of 40 for Tatoeba. chrF++ differences of this size are noise at n = 40,
  but reading the outputs fugumt is clearly less prone to hallucinated Wikipedia-style text.
- **Decision:** Tatoeba stays the default because fugumt is CC-BY-SA-4.0; fugumt is opt-in. `facebook/m2m100_418M` was not scored (its cache entry was 3.6 GB, too large for this
  machine); `madlad400-3b-mt` is deferred to WS5 (needs CTranslate2 INT8 to fit in RAM).
- **Plan target not met:** acceptance was chrF++ >= 25; we reached 17.9 (Azure 38.3). The plan's fallback applies: Japanese goes to Azure when a key exists (already first in the
  provider chain), and the README states that offline Japanese is weak.

### Step 2. Target-language tokens for the multi-target Marian models
- **Change:** `>>cmn_Hans<<` for en->zh and `>>ara<<` for en->ar are prepended to every source sentence (the model cards say the token is required); the engine raises if the token
  is not in the tokenizer vocabulary; unit tests assert presence, position, and absence for other pairs.
- **Result:** **no measurable effect.** zh 17.8 -> 16.4 chrF++ (BLEU 22.5 -> 20.5), ar 32.1 -> 30.4 (BLEU 7.9 -> 8.3), all inside the +-2 noise of 40 segments. The plan's hypothesis
  (missing token as the cause of weak zh/ar) is **not supported**: the models already produced Simplified Chinese and Standard Arabic. The token is kept because the model card requires it.
- **Side finding (not in the plan):** the zh output uses half-width ASCII punctuation whereas the references use full-width; chrF++ counts punctuation characters, so normalising
  punctuation for zh/ja could raise scores. Not implemented.

### Step 3. Preload and warm models at startup
- **Change:** FastAPI `lifespan` runs `preload_models()` (`PRELOAD_MODELS`, default `ner_en`; also `ner_multi`, `mt:<src>-<tgt>`); failures are logged and never stop startup;
  `GET /health/models` reports preload status, loaded NER/MT models, and disk space.
- **Result (real model, fresh process each):** first user request **17.36 s -> 0.09 s**; the 15.2 s moves to startup.

### Step 4. CPU threads
- **Measurement 1 (one NER call, medium text, p50, three alternating rounds, 10 calls each):** 4 threads 1,668-1,784 ms vs 8 threads 1,383-1,420 ms (8 is about 20% faster).
- **Measurement 2 (4 NER calls + 14 translated sentences, as in a document job):** global 8 threads: NER 4.7 s, MT 24.6 s, together 26.4 s; global 4 threads: 5.3 s, 18.4 s, 20.6 s;
  4 threads set per task: 5.2 s, 18.2 s, 20.2 s. Eight threads makes translation 34% slower and the combined job 28% slower (SMT over-subscription).
- **Change:** `configure_threads()` sets `torch.set_num_threads` explicitly: `TORCH_THREADS`, else physical cores (psutil), else PyTorch's default. `TORCH_THREADS` is also passed to
  ONNX Runtime sessions. 8 threads stays available as an opt-in for single-request NER servers.

### Step 5. ONNX Runtime / INT8 for English NER
- **Export tool:** `backend/export_onnx_ner.py` (torch.onnx legacy exporter, opset 17, dynamic batch and sequence axes; `quantize_dynamic`, QInt8, per_channel=False as the plan advises).
  Runtime: `backend/onnx_ner.py` wraps an `onnxruntime` session in a `PreTrainedModel` stub so the Hugging Face pipeline (tokenizer, label map, `aggregation_strategy="first"`) and the
  app's `_clean_entities` are unchanged. Selected with `NER_ONNX_DIR` and `NER_ONNX_FILE`.
- **Sizes:** fp32 431 MB (= 107,726,601 parameters x 4 bytes), INT8 108 MB.
- **Raw speed, 3 chunks, 4 threads:** PyTorch fp32 1,274 ms, ONNX fp32 862 ms (1.48x), ONNX INT8 796 ms (1.60x). PyTorch `quantize_dynamic`: 1.32x and 3 of 12 entities lost on a test text.
- **Accuracy gate (full test sets, paired bootstrap vs PyTorch fp32):**
  - ONNX fp32: **identical predictions** on WNUT-2017, BTC and FIN (difference exactly 0.000, CI [0, 0]).
  - ONNX INT8: WNUT-2017 +0.002 [-0.008, +0.012]; FIN -0.001 [-0.014, +0.011]; **BTC -0.012 [-0.018, -0.006], permutation p = 0.0004.**
    INT8 therefore **fails the plan's "<= 0.01 F1 lost on every set" gate** on BTC.
- **End-to-end latency (batch 1, 30 calls, 1 repeat):** short p50 230 -> 124 ms; medium p50 about 1,437-1,561 -> 861 ms, p95 about 1,858-2,003 -> 1,274 ms; INT8 medium p50 854 ms
  (no faster than fp32 here) with peak RAM 0.67 GB against 0.99 GB.
- **Decision:** recommend **ONNX fp32** (about 1.7-1.9x faster, identical output); INT8 only if memory matters. ONNX is opt-in (requires an export step).
- **Environment incident:** `pip install onnx` pulled protobuf 7.x, which broke three unrelated Google packages; reverted to protobuf 5.29.6 and kept `onnx` in an isolated `--target` folder
  used only by the export script (`ONNX_TOOLS_DIR`). A fresh virtualenv was rejected by Windows Application Control (a numpy DLL), so none is used.

### Step 6. Chunking versus overlapping windows
- **Observation:** the existing chunker already splits at sentence ends, so cuts inside a name are rare (abbreviations such as "N.A." or "St. Louis").
- **Change:** `NER_STRIDE_TOKENS` (Hugging Face stride, 3,000-character pieces) and `NER_CHUNK_CHARS` are configurable; defaults unchanged.
- **Result (documents of 15 consecutive test sentences, exact character-span F1, ONNX fp32):**

| documents | chunks 800 (default) | windows, stride 64 | chunks 300 |
|---|---|---|---|
| FIN (20 docs, ~3,500 chars) | 0.178 | 0.161 | 0.185 |
| WNUT-2017 (60 docs) | 0.542 | 0.510 | 0.556 |
| BTC (60 docs) | 0.307 | 0.279 | 0.303 |

  Windows were worse on all three sets and up to 25% slower; chunk size 300 vs 800 is within noise. **Not adopted.** Caveat: the documents join unrelated sentences.
  Open question: one-tweet-at-a-time BTC F1 is 0.401 but 0.307 in 15-tweet documents; the cause is not established.

### Step 7. Batching
- **Measurement (20,078-character document, 28 chunks, 4 threads):** PyTorch batch 1 / 4 / 8 / 16 / 32 = 15.3 / 16.7 / 17.8 / 18.4 / 17.7 s; sorting chunks by length made no difference
  (15.3 / 17.9 / 17.8 / 18.2 / 17.9 s), so padding is not the cause. ONNX fp32: 9.9 / 12.3 / 14.6 / 14.4 s for batch 1 / 4 / 8 / 32.
- **Change:** `run_ner` batch size now defaults to 1 (`NER_BATCH_SIZE`); it was 8. Together with ONNX a long document takes 9.9 s against 17.8 s before.

### Step 8. Result cache
- **Change:** `result_cache.py`, SQLite in `~/.cache/annotation-tool/results.sqlite` (outside OneDrive), key = sha256 of (schema version, task, model identity and settings, language(s), text).
  NER is cached per chunk with offsets stored relative to the chunk and shifted on reuse; translation per piece and only when the preferred provider produced it. Errors degrade to a miss;
  size-capped (`RESULT_CACHE_MAX_ROWS`); `RESULT_CACHE_PATH=off` disables it.
- **Result:** the same 20,078-character document: 16.0 s -> 57 ms; the same 14 sentences en->fr: 28.6 s -> 3 ms; results identical.

### Step 9. Model cache location and disk space
- **Change:** `HF_HOME` documented with model sizes; `disk_status()` logs a warning at startup and reports free GB in `/health/models` when below `MIN_FREE_GB` (default 3).

### Tests
Backend tests: 142 -> **183 (181 passed, 2 skipped)**. New: target tokens and Japanese model (4), preload and `/health/models` (7), threads (4), ONNX selection (3),
chunk/stride/batch settings (5), disk space (3), result cache (13). The ONNX adapter itself was tested manually against the real exported model, not in the unit suite.

### Problems met in WS1 and how they were handled
- A timing experiment overwrote the WS0 latency baseline file: result files for non-default thread counts now get a `__t<N>` suffix, and `--no-save` exists.
- A unit test meant to fake the model loader still tried to download a 1 GB multilingual model (the patch did not take effect), so the test run appeared to hang; the test now replaces
  `transformers` in `sys.modules`, and the partial download was deleted.
- `facebook/m2m100_418M` took 3.6 GB of the model cache and brought free disk to 1.2 GB; stopped, deleted, and recorded as not evaluated.
- Several long jobs hit the 10-minute foreground limit or a paused machine and were moved to the background by the tool; each was re-checked and re-run in the foreground where needed.
- Two of my own progress timestamps were not read from the clock; all are read from the clock again.

### Not done / limits
- Offline Japanese did not reach 25 chrF++ (17.9). Chinese and Arabic did not improve. zh/ja punctuation normalisation was noticed but not tried.
- ONNX is opt-in and the INT8 file fails the accuracy gate; the multilingual NER model has no ONNX build yet; roberta-large was not re-measured with ONNX.
- Latency numbers use 30 calls and one repeat (plan: 100 and 3); the long-text latency size (20,000 chars) was measured only as a whole-document time.
- Translation cache keys cover the beam setting and the Japanese model override only; other future translation settings must be added to the key.

### Decisions needed from the mentor (raised at the end of WS1, still open)
1. **Offline English to Japanese default model.** `Helsinki-NLP/opus-tatoeba-en-ja` (Apache-2.0) is the default: chrF++ 17.9, but 5 of 40 outputs were flagged as suspect (hallucinated
   Wikipedia-style text). `staka/fugumt-en-ja` scored 16.4 with only 1 of 40 suspect and visibly more coherent output, but is CC-BY-SA-4.0 (share-alike). Should the share-alike model become
   the default, or stay opt-in (`LOCAL_MT_JA_MODEL`)? Either way Azure (38.3) is the recommended route for Japanese.
2. **ONNX Runtime fp32 as the recommended NER runtime.** It gives identical predictions and is about 1.7-1.9x faster, but needs a one-time export step and an optional dependency, so it is
   opt-in. Should it be made the default (export performed at install or first start)? The INT8 file is not recommended (it lost 0.012 F1 on Twitter text).

### Problems it solves for the project
Cold-start latency (17.4 s -> 0.09 s), CPU inefficiency (1.7-1.9x faster NER with identical output, document NER about 1.8x faster, a harmful batching default removed),
repeat-work cost (cache), the broken offline Japanese model (4.4 -> 17.9), and disk-full failures (visible warning and a documented model location).

---

## WS2. English NER: large-model accuracy at small-model speed

Status 2026-11-16: steps 2.1-2.5 and 2.7 done (training on a free Colab T4, evaluation on the laptop). Step 2.6 (financial rules) not done. Results are in the section 'WS2 results' below.

### Step 2.1. Bake-off on the full test sets (strict F1 [95% CI]; paired bootstrap against bert-base-NER)

| model | WNUT-2017 (1,287) | BTC (2,000) | FIN (305) | p95, 2,000 chars, batch 1 |
|---|---|---|---|---|
| dslim/bert-base-NER (current) | 0.493 [0.459, 0.525] | 0.401 [0.382, 0.422] | 0.175 [0.127, 0.225] | 2,003 ms (PyTorch), 1,274 ms (ONNX fp32) |
| dslim/distilbert-NER | 0.427 [0.396, 0.459]; **-0.066 [-0.089, -0.043]** | 0.337 [0.318, 0.358]; **-0.064 [-0.076, -0.052]** | 0.182 [0.134, 0.234]; +0.007 (n.s.) | 1,117 ms |
| Jean-Baptiste/roberta-large-ner-english | 0.554 [0.522, 0.584]; **+0.062 [+0.031, +0.093]** | 0.581 [0.566, 0.596]; **+0.181 [+0.164, +0.196]** | 0.222 [0.139, 0.295]; +0.047 [-0.019, +0.106] (n.s.) | 6,371 ms |

- roberta-large is the clear accuracy leader and therefore the **teacher**; it is 3.0-3.3x slower than bert-base in PyTorch (822 s vs 275 s on BTC, 751 s vs 228 s on WNUT).
- A plain small model (DistilBERT) loses 0.06 F1 on WNUT-2017 and BTC, so "use a smaller model" does not remove the trade-off; bert-base through ONNX (861 ms) matches DistilBERT's
  speed (844 ms) with better accuracy, so ONNX bert-base is the speed bar a student must beat.
- Not run: bert-large-NER (full sets), spaCy `en_core_web_trf` (installing spaCy risks the environment again), GLiNER-small (left out on the owner's instruction to follow the plan
  document without the teacher's suggestions), TweetNER7.
- Mistake found and fixed: the WS1 result cache made a first DistilBERT latency run look like 3 ms (warm-up texts equal to timed texts); `evaluation/common.load_backend` now forces
  `RESULT_CACHE_PATH=off`.

### Step 2.2. Label harmonisation
`evaluation/label_maps.py`: one table mapping every dataset's types to PER, ORG, LOC, MISC (WNUT: person->PER, corporation/group->ORG, location->LOC, product/creative-work->MISC).
Finding: the label schemes differ between models and must never be assumed: roberta-large predicts **plain types without B-/I-** (O, PER, ORG, LOC, MISC), bert-base uses
O,B-MISC,I-MISC,B-PER,..., and distilbert-NER orders its BIO labels differently again.

### Step 2.3. Training mix (`training/build_mix.py`)
Train splits only: CoNLL-2003 (12,589 sentences after cleaning), BTC (6,312), WNUT-2017 (2,296), FIN (978) = **22,175 sentences**; dev mix (WNUT 1,004, BTC 993, FIN 150 = 2,147) for
checkpoint selection only. Leakage control: every training sentence whose normalized text or "skeleton" (letters and digits only, URLs and @mentions removed) occurs in any test set we
report on (CoNLL, WNUT, BTC, FIN, WikiANN test) was dropped: 310 exact + 16 near-duplicate CoNLL, 10 near-duplicate BTC, 11 FIN. Exact duplicates inside the training data were also removed
(1,126 in CoNLL, 99 in WNUT, 16 in BTC, 29 in FIN).
Consequence (as the plan notes): using BTC, WNUT and FIN training data makes those three test sets **in-domain** for the resulting student, so their scores are not comparable with the
zero-shot baselines. Experiment C (CoNLL-only) exists to give a fair zero-shot comparison.

### Step 2.4-2.5. Distillation code (`training/distill.py`, tested)
- Teacher labelling: per-word **type logits** (O, PER, ORG, LOC, MISC) at the first sub-word of each word, for three case variants (original, lower-case, upper-case). B-/I- teacher labels are
  added up per type, so teachers with either label scheme work.
- Student: 9 BIO labels. Loss = alpha * CE(gold BIO) + (1 - alpha) * T^2 * KL(teacher type distribution || student type distribution), with alpha 0.5 and T = 2; the student's type
  probability is the log-sum-exp of its B- and I- logits per type (temperature applied first). Boundaries therefore come from the human labels only.
  (The plan writes KL(student || teacher); the standard direction, teacher as the target, is used.)
- Case augmentation: per sentence and epoch, original 0.65, lower-case 0.30, upper-case 0.05 (the plan: lower 0.3, upper 0.05); the teacher scores the augmented text itself.
- AdamW, lr 5e-5, 10% warm-up with linear decay, batch 32, 4 epochs, gradient clipping 1.0, fp16 autocast on GPU, dev F1 every half epoch and best-checkpoint saving.
- Unit tests (7) cover label grouping for both teacher schemes, BIO span decoding, case variants, the loss (matched student small, wrong student large, B vs I identical under the
  teacher term, alpha = 1 equals plain cross-entropy, no NaN when a batch has no gold word). A NaN bug for a batch without labelled words was found by these tests and fixed.
- End-to-end smoke tests on the laptop CPU (teacher dslim/bert-base-NER, student distilroberta-base): the pipeline runs, and on 480 sentences / 90 steps the loss fell 1.73 -> 0.47 and
  WNUT dev F1 rose 0.37 -> 0.45 -> 0.53. The saved student loads and predicts through `evaluation/run_all.py`. The DeBERTa-v3-small tokenizer maps every word correctly.
- **Why Colab:** measured CPU training speed on this laptop: DistilBERT 4.6 s, DistilRoBERTa 4.4 s, DeBERTa-v3-small 7.9 s per batch of 16, i.e. 107 / 102 / 183 minutes per epoch over the
  22,175 sentences; teacher labelling at about 2.4 sentences/s would take about 2.5 hours. A full distillation would need 8+ hours of laptop time, so (the owner's decision) it runs on a free
  Colab T4 GPU: `WS2_Colab/WS2_Distillation_Colab.ipynb` + `colab_bundle.zip` (distill.py, colab_runner.py, train and dev mixes), four experiments: A distilroberta + teacher (main),
  B distilroberta without teacher (ablation), C distilroberta trained on news only (zero-shot control), D deberta-v3-small + teacher.
- Differences from the plan: no extra unlabelled in-domain text (the plan suggests 100k-300k sentences; none is available without licence questions), so the teacher labels the 22,175 gold
  sentences only; one seed by default (the notebook has an optional cell for seeds 1 and 2).

### WS2 results (added after the Colab run, 2026-11-16)

**Training run.** `WS2_Colab` notebook on a free T4: four experiments, 22 minutes in total (D alone 7.8 minutes, so A, B and C together about 14), one seed, 4 epochs, batch 32, lr 5e-5.
Dev-set mean F1 at the best checkpoint (WNUT/BTC/FIN dev, used only to choose checkpoints): A 0.678, B 0.815, C 0.526, D 0.747.

**Test-set results** (strict F1 [95% CI], full splits; table with intervals and the speed table are in `evaluation/RESULTS.md`, section "WS2"):

| model | WNUT-2017 | BTC | FIN | status of the three sets for this model |
|---|---|---|---|---|
| bert-base-NER (default) | 0.493 | 0.401 | 0.175 | zero-shot |
| roberta-large (teacher) | 0.554 | 0.581 | 0.222 | zero-shot |
| A distilled, in-domain | **0.558** | 0.630 | 0.296 | in-domain |
| B no teacher, in-domain | 0.490 | 0.808 | 0.759 | in-domain |
| C distilled, CoNLL only | 0.523 | 0.565 | 0.206 | zero-shot |
| D deberta distilled, in-domain | 0.549 | not run | 0.342 | in-domain |

**Findings**
1. **Memorisation inflates the in-domain scores.** `evaluation/overlap_check.py`: 2.3% of WNUT test entities, 41.7% of BTC and 73.6% of FIN (91% of FIN person names) also occur as entities in the training
   data. B's BTC 0.808 and FIN 0.759 therefore mostly reflect memorised names and contract boilerplate. The sentence-level duplicate filter removed exact and near-duplicate sentences but cannot remove
   repeated entities. Only WNUT-2017 (new names) and the zero-shot student C are fair tests of generalisation.
2. **The teacher is what generalises.** On WNUT-2017: A 0.558 and D 0.549 match the teacher (0.554, A-teacher +0.004 [-0.018, +0.025]); B (identical data, no teacher) scores 0.490, i.e. no better than bert-base.
   B is best on the dev set (0.815) because the dev sets resemble its training data; the dev set is a misleading selector for generalisation here.
3. **Zero-shot distillation works.** C, trained only on CoNLL news with teacher soft labels and case augmentation, beats bert-base on Twitter by +0.164 [+0.146, +0.180] and is within 0.017-0.031 of the
   teacher, at about half of bert-base's compute. (An ablation "C without teacher" was not run, so the contribution of the teacher versus case augmentation in this setting is not separated.)
4. **Speed.** Student A: 956 ms p95 in PyTorch (bert-base 2,003 ms), 670 ms with ONNX fp32 (3.0x faster than today's default, 9.5x faster than the teacher), 0.74-0.88 GB RAM. ONNX predictions are identical to
   PyTorch for this student (difference 0.000 on WNUT and FIN).
5. **DeBERTa (D)** is no clearly better than DistilRoBERTa (WNUT 0.549 vs 0.558, FIN 0.342 vs 0.296 in-domain) and about 1.5x slower on CPU (FIN 107 s vs 71 s), so DistilRoBERTa is preferred.

**Gate (WS2.7).** Part (a): A is above bert-base on all three sets with CIs above 0 (WNUT +0.065 [+0.033, +0.096], BTC +0.230, FIN +0.121). Part (b): p95 956 ms <= 2,003 ms. **A passes.**
C passes on BTC (+0.164), is borderline on WNUT (+0.031 [0.000, +0.062]) and not reliable on FIN (+0.030 [-0.024, +0.080]).

**Decision taken: not made the default.** The app gets `NER_MODEL_EN` (a model id or local folder) so the student can be tried, but the default stays bert-base-NER because (i) publishing or bundling a 316 MB model
and its licence questions (CoNLL-2003 text is Reuters-copyrighted, the FIN dataset's original licence is unverified, distilroberta-base is Apache-2.0, the teacher is MIT) need the mentor's decision,
(ii) accuracy outside tweets, WNUT-style text and finance text is unmeasured. Model card: `evaluation/MODEL_CARD_student_A.md`.

**Step 2.6 (ORG-suffix and defined-term rules for financial text): not done.** FIN's test set is 73.6% memorisable, so any rule gain cannot be measured cleanly there; the plan's in-house gold set (section 8.3)
is the right test and does not exist yet.

**Problems met in WS2 and how they were handled**
- Disk filled to 0.38 GB after downloading 1.5 GB of models plus the zip; five experiment-only caches (deberta-v3-small, distilroberta-base, opus-mt-en-fr, distilbert-NER, fugumt, about 1.9 GB) were deleted, and the
  models were placed outside OneDrive. The Recycle Bin (1.6 GB) was left untouched.
- The teacher label scheme differs from the student's (plain types versus BIO) and distilbert-NER orders its BIO labels differently: handled by distilling type probabilities (B- and I- added up) and learning boundaries from gold labels.
- The WS1 result cache made a DistilBERT timing look like 3 ms: evaluation scripts now force the cache off.
- A NaN in the loss for a batch without gold words was found by unit tests and fixed.
- Two result files would have shared the name `best`: `run_all.py` and `bench_latency.py` accept `name=path`.
- A DeBERTa evaluation run reported 8,682 s because the laptop was suspended mid-run; that timing is invalid and not used.
- Colab showed a harmless pip dependency warning (gradio / diffusers) and the quick check, the real run and the Drive copy all worked on the first attempt.

**Not done / limits.** One seed only (the plan asks for three; a notebook cell exists); no extra unlabelled in-domain text (the plan suggests 100k-300k sentences); D not run on BTC and not timed; student C not timed with ONNX;
INT8 of the student not evaluated for accuracy; the Pareto plot labels overlap slightly; accuracy beyond the three domains is unmeasured.

**Problems it solves for the project.** It shows that a small model can reach the accuracy of the large one on unseen names at 3x the speed of today's default, that the earlier "speed versus accuracy" choice
(question 1 to the mentor) was a false choice, and, equally important, it shows how an easy-to-compute benchmark number (BTC 0.81, FIN 0.76) can be mostly memorisation, which changes what must be built next
(an in-house gold set built from realistic documents).

---

## WS3. Hindi and other-language NER

Status 2026-11-18 12:50 (WS3 CLOSED for the agreed scope; see the closing entry at the end of this section's updates). Earlier status line: Hindi and the regional-language scope are done and measured (IndicNER, indicbert-hi, GLiNER multi and GLiNER-X on Hindi and 10 other Indian languages; per-language status system in the app; open-licence Hindi default).
**Still open from the WS3 brief:** Hinglish fix and test set (3.4, unmeasured); NER measurement for Russian, Arabic and Japanese (no UNER PUD / ANERcorp / stockmark runs; `uner_all` is 4.4 GB); latency protocol E3 on Hindi text; a licence-clean model for the seven non-Indian languages (GLiNER-X base is the measured candidate for de/fr/es, not yet wired); Odia and Assamese (no usable open model); live end-to-end test of the app with regional languages (blocked by RAM).
(Original 2026-11-17 status, now superseded: IndicNER was not yet measured; 3.5 fine-tuning not needed; 3.7 had numbers for de, es, fr, zh only.) Full tables: `evaluation/RESULTS.md`, section "WS3".

### 3.1 Test data (frozen in `MANIFEST.json`, scored through `run_all.py` via new `LOCAL` datasets in `eval_ner.py`)
- Naamapadam Hindi (ai4bharat, CC0): the **gold** test split, 867 sentences (864 after dropping 3 empty ones), 1,929 entities (PER, ORG, LOC); the validation split is also kept. The 492 MB silver training split is not kept.
- HiNER-collapsed (cfilt, CC-BY-SA-4.0): test split 21,657 sentences, a fixed deterministic subset of every 7th sentence (3,094 sentences, 7,840 entities); the full set would take about an hour per model on this CPU.
- MultiCoNER v2 (CC-BY-4.0) dev splits for de, es, fr, zh, hi (about 510-860 sentences each). Its 33 fine-grained types are mapped as the plan says: all person subtypes to PER, group and corporation types to ORG, location types to LOC, the rest to O.
  Caveat: the benchmark is lower-cased, unpunctuated, short and low-context on purpose, so it is a stress test. Universal NER has no Hindi and was not used.

### 3.3 Hindi results (strict F1 with 95% CI; `neuronsbyisshu/indicbert-hi-ner-naamapadam`, CC0, BERT with a 250k-token multilingual vocabulary, 7 BIO labels, versus the previous `Davlan/xlm-roberta-base-wikiann-ner`)

| test set | previous | new | difference |
|---|---|---|---|
| Naamapadam gold (the new model's home dataset) | 0.650 [0.626, 0.675] | 0.827 [0.807, 0.847] | +0.177 [+0.155, +0.198] |
| HiNER (independent) | 0.527 [0.516, 0.537] | 0.755 [0.746, 0.763] | +0.228 [+0.218, +0.238] |
| MultiCoNER v2 hi dev (independent, hard) | 0.421 [0.381, 0.466] | 0.601 [0.555, 0.640] | +0.179 [+0.134, +0.218] |

ORG is the weakest type for both (new: 0.73, 0.64, 0.49 on the three sets); the previous model's wrong-boundary share on HiNER was 24% against 6%. The 0.827 equals the score reported on the model's card, which is a reproduction check.
The first attempt to load the model failed (`Tokenizer class TokenizersBackend does not exist`): its tokenizer was saved by a newer transformers than the pinned 4.57.6. The fix builds a `PreTrainedTokenizerFast` directly from `tokenizer.json` and the special tokens in `tokenizer_config.json`
(`eval_ner.fast_tokenizer`, `main._plain_fast_tokenizer`), so the environment was not upgraded.

### 3.4 Hinglish
Five realistic sentences: `langdetect` said Indonesian x3, Swahili and English (29%), never Hindi; the same sentences in Devanagari were detected as Hindi with probability 1.00. Entities were partly found; "Rahul Mumbai" was merged and "Priya" missed.
A sample of five, not a test set. The plan's remedy (transliteration with IndicXlit, then the Hindi model) was not built (heavy install in an environment that was already broken once by a dependency upgrade); no hand-labelled Hinglish set exists. Recorded as a known limitation.

### 3.6 Replacing the Hindi model in the app
`NER_MODEL_HI` (default: the new model; any id or folder) and `ner_model_name(lang)`; Hindi no longer uses the unlicensed Davlan model. `THIRD_PARTY_NOTICES.md`, the README (Hindi numbers, limitations), `project_documentation.md` and `.env.example` updated.
**Correction (2026-11-17, found while planning the next step):** this paragraph originally said the previous model also tagged DATE, so Hindi would lose date highlighting. That was wrong. The previous model's output head has B-/I-DATE labels, but its saved predictions contain **0 dates on 4,472 Hindi sentences** (Naamapadam 864, HiNER 3,094, MultiCoNER 514) and 2 dates on 2,737 German, Spanish and French sentences, so dates were effectively never detected. Nothing was lost; the new model also tags PER, ORG and LOC only. `NER_MODEL_HI` still allows going back to the old model.
The model is 1.1 GB and downloads on first use like the others. The NER result cache's format version was bumped to 2 so no stale entry (including old Chinese results) is reused.

### 3.7 Other languages (the app's multilingual model, MultiCoNER v2 dev, strict F1): German 0.341, Spanish 0.310, French 0.264, Chinese 0.281 (after the fix); stress-test numbers that underestimate ordinary text. No test set for Russian, Arabic or Japanese; no alternative model evaluated
(`uner_all` is 4.4 GB; GLiNER-based candidates excluded by the owner's instruction), so **the Davlan model, which has no declared licence, is still used for every language except English and Hindi** (the release blocker remains for those).

### A bug found by the multilingual measurement: Chinese and Japanese entities spanned whole clauses
MultiCoNER Chinese scored strict F1 **0.000** (partial 0.165). Two causes in the app's own code: (1) Chinese and Japanese have no spaces, so the tokenizer's single "word" is the whole clause and aggregation `first` labels all of it; (2) `_snap_to_token` then grew each entity
to the nearest space or punctuation mark. Fix: aggregation `simple` and no snapping for zh and ja (`NO_SPACE_LANGS`). Result: 0.020 with (1) alone, **0.281** [0.241, 0.317] with both. The app's real Chinese and Japanese highlighting was affected, not only the benchmark.
Japanese receives the same fix but there is no Japanese test set, so its effect is unmeasured. Three unit tests pin the behaviour.

### Tests
Backend tests: 183 to **191 (189 passed, 2 skipped)**: model selection per language, Hindi warm-up, tokenizer fallback (and that other errors are not swallowed), snapping off for unspaced scripts, grouping mode per language.

### Problems met in WS3 and how they were handled
- Disk fell to 0.47 GB (model downloads, the extracted 492 MB Naamapadam training split, Windows swap): deleted the training split at once, the roberta-large teacher cache (1.35 GB) and the zh/ar/en-jap translation caches (1.2 GB, re-downloadable).
- A segmentation fault while loading weights, once, under low memory (1.2 GB free of 7.3 GB); the identical command succeeded on retry. Memory and disk are tight on this laptop.
- Two hand-written code strings contained raw newlines (a tool-quoting trap seen before); fixed with the edit tool.
- The first evaluation of the Naamapadam files exposed three empty sentences that a pipeline cannot read; they are dropped and documented (864 of 867 used).

### Not done / limits
IndicNER (needs login); the two HiNER-trained models; fine-tuning; the Hinglish fix and test set; any NER measurement for Russian, Arabic and Japanese; a replacement for the Davlan model for the seven non-English, non-Hindi languages; the in-house gold sets for English and Hindi (plan section 8.3, still pending the mentor's decision).
MultiCoNER dev (about 500-850 sentences per language) gives wide intervals (about +-0.03-0.04).

### Problems it solves for the project
Hindi, the project's core goal, now has measured accuracy (0.83 / 0.76 / 0.60 on three datasets), a much better model (+0.18 to +0.23 F1) with a clear CC0 licence that removes the release blocker for Hindi, and a faster one; the app no longer highlights whole clauses for Chinese;
and the multilingual claims in the README are replaced by measured, caveated numbers.

### Indian regional languages: assessment (2026-11-17, requested by the owner after WS3)

**Question:** are Bengali, Tamil, Telugu, Marathi, Gujarati, Kannada, Malayalam, Punjabi, Odia and Assamese supported? **Answer: not exposed; partly working underneath.**
- App language lists (frontend `HomeScreen.tsx`, `HistoryScreen.tsx`; backend `local_translator.SUPPORTED_LANGS`): English, Hindi, French, Spanish, German, Chinese, Arabic, Japanese, Russian only.
- `langdetect` has profiles for hi, bn, ta, te, mr, gu, kn, ml, pa, ur, ne; **not for Odia or Assamese**.
- The multilingual NER model (Davlan) lists as, bn, gu, mr, pa, ur and hi among its 20 training languages (model card); not ta, te, kn, ml, or. It also does not list de, ja or ru, which the app offers. Its licence is undeclared.
- Azure Translator translated a test sentence correctly into bn, ta, te, mr, gu, kn, ml, pa, or, as, ur, ne and hi (13 calls, one transient network error on the first Hindi call, retried successfully).
- Offline translation: `indic_processor._FLORES_CODES` already covers about two dozen Indian language codes and the pinned IndicTrans2 rotary en-indic / indic-en models are multi-language (22 scheduled languages per the model family; not tested here); the app enables only en-hi.
- Chunking: an 800-character chunk is 203-330 XLM-R pieces in every Indian script (Assamese highest), under the 512 limit.

**Measured NER baseline** (Davlan multilingual model, Naamapadam human-annotated test sets, CC0, frozen in `MANIFEST.json` as `nm_<lang>`, first 300 sentences per language, strict F1 [95% CI]):
Malayalam 0.687 [0.627, 0.737]; Gujarati 0.652 [0.601, 0.702]; Kannada 0.635 [0.579, 0.681]; Telugu 0.629 [0.577, 0.679]; Marathi 0.617 [0.559, 0.669]; Bengali 0.559 [0.499, 0.615]; Tamil 0.517 [0.466, 0.565]; Punjabi 0.480 [0.413, 0.537];
Assamese 0.196 [0.053, 0.320] (51 sentences); Odia 0.140 [0.104, 0.175]. Tamil, Telugu, Kannada and Malayalam work although unlisted (transfer from related languages); Odia and Assamese do not.
Test-set sizes: as 51, bn 607, gu 1,076, kn 1,019, ml 974, mr 1,080, or 994, pa 993, ta 758, te 847.

**Suggested plan** (see `Indian_Regional_Languages_Assessment.pdf`): (1) measure `ai4bharat/IndicNER` (MIT, as/bn/gu/hi/kn/ml/mr/or/pa/ta/te; gated, needs the owner's Hugging Face login) on the ten frozen sets; (2) expose the languages with per-language quality labels and a language-to-model table;
(3) script-based detection for Odia and Assamese; (4) enable IndicTrans2 targets and compare with Azure on FLORES+/IN22; (5) only if needed, fine-tune or distil from IndicBERTv2 (MIT, 24 languages) with the WS2 Colab recipe; (6) transliteration (IndicXlit) for romanised input; (7) native-speaker test sets for priority languages.
Open questions to the owner/mentor: which languages are the priority, the Hugging Face login, whether a 'beta' label is acceptable.

### Indian regional languages: first open-licence measurements (2026-11-17, after the owner's priorities: Hindi first, everything open source)
Owner decisions: the mentor wants regional-language support with open-source models; Hindi is the top priority; the order of the other languages is mine. The owner created the Hugging Face login (read token, user `muskan-424`; the token was never shown in the chat).
Full table in `evaluation/RESULTS.md` ("Indian languages: open-licence NER candidates"). Summary (strict F1, 300 sentences per language): `ai4bharat/IndicNER` (MIT) beats the unlicensed old model on Bengali (+0.158), Gujarati (+0.084) and Tamil (+0.101), ties on Telugu, and is **worse on Marathi (-0.112)**
and on Hindi (0.704 against 0.827 for the CC0 Hindi model). **The Hindi-only CC0 model scores 0.792 on Marathi (+0.175 over the old model)**: zero-shot transfer through the shared Devanagari script. Not yet measured with IndicNER: Kannada, Malayalam, Punjabi, Odia, Assamese.
**Correction of an earlier statement:** the WS3 text that Hindi "loses date highlighting" was wrong; the old model predicted 0 dates on 4,472 Hindi sentences (documents corrected, see the correction note in WS3, 3.6).
Operational problems: IndicNER's weights download stalled twice (xet transfer, then a slow route) and succeeded with `HF_HUB_DISABLE_XET=1`; the laptop was overloaded (CPU 100%, under 1 GB RAM free; VS Code background processes), the machine suspended during one run (a 21,410 s timing artefact), and the evaluation of the remaining five languages was not run.
Proposed language order (owner asked for my arrangement): Hindi, Marathi (now 0.79 with no new model), Bengali, Tamil, Telugu, Gujarati, Kannada, Malayalam, Punjabi, Odia, Assamese; beta-label thresholds (Stable F1 >= 0.75 with CI floor >= 0.70 on >= 500 human-labelled sentences, Beta 0.50-0.75, Experimental < 0.50) proposed and awaiting the owner's and mentor's agreement.

### Colab evaluation package and the per-language status table (2026-11-17, evening)
- **Beta thresholds agreed by the owner** and implemented in `backend/language_status.py`: stable = strict F1 >= 0.75, lower end of the 95% range >= 0.70, >= 500 human-labelled sentences, open licence, and a test made by native speakers; beta = 0.50-0.75 or any
  condition for stable still missing (the reasons are listed); experimental = F1 < 0.50; blocked = no open licence. `evaluation/make_language_status.py` computes the table from the evaluation results (best open-licence model per language; the run file with the most sentences wins)
  and writes `backend/language_status.json`; `GET /api/languages` serves it (public). The frontend badge is not built yet. 14 tests (rules, edge cases, endpoint, loader, consistency of the shipped file).
  Current table (before the Colab run): Hindi beta (0.827, n=864; only "no native-speaker test" is missing), Marathi beta (0.792, n=300, Hindi model), Bengali beta (0.716), Gujarati beta (0.736), Tamil beta (0.617), Telugu beta (0.623); Kannada, Malayalam, Punjabi, Odia and Assamese "blocked"
  (only the unlicensed model has been measured). `NATIVE_TEST` in the generator is False for every language, deliberately conservative: whether Naamapadam's annotators count as native speakers is the mentor's call.
- **Colab evaluation notebook** (`major/WS3_Colab/WS3_Evaluate_Models_Colab.ipynb` + `colab_eval_bundle.zip`, built by `training/make_eval_bundle.py`): scores IndicNER, the Hindi CC0 model and the old multilingual model on the full test sets of Hindi and ten more Indian languages (13 test sets) on a GPU;
  the Hugging Face token is read from a Colab secret, never typed. To make this possible the entity clean-up code moved from `main.py` into `backend/ner_clean.py` (no web imports; `main.py` imports it, behaviour unchanged, all tests pass), `run_all.py` loads the web app only for `app`,
  and `eval_ner.make_pipeline` uses a GPU when present. Verified in a clean folder with no web app: the Assamese test set scored through the bundle (the Hindi model scored 0.467 [0.300, 0.609] on Assamese against 0.196 for the old model; 51 sentences).

### Indian languages on the full test sets (Colab GPU, 2026-11-17) - results
Notebook `WS3_Evaluate_Models_Colab.ipynb` run by the owner (Hugging Face token supplied as a Colab secret; results returned as `ws3_runs.zip`, 39 prediction files, copied into `evaluation/runs/`). The old model's Colab scores equal the laptop's (reproducibility check). Full table: `evaluation/RESULTS.md`, section "Indian languages on full test sets".
- **The CC0 Hindi-only model `indicbert-hi-ner-naamapadam` is the best open-licence model on Hindi and eight other languages**: Marathi 0.831, Bengali 0.808, Tamil 0.750, Telugu 0.854, Gujarati 0.825, Kannada 0.826, Malayalam 0.847, Punjabi 0.732 (strict F1, 600-1,080 sentences each), +0.10 to +0.29 over IndicNER (MIT) and ahead of the unlicensed old model everywhere.
  Its model card reports the same zero-shot numbers for bn / ta / te (0.808 / 0.751 / 0.853); this run gives 0.808 / 0.750 / 0.854. Transfer works through IndicBERTv2's pretraining on 24 Indian languages.
- **Odia: unusable** (best 0.271, IndicNER; indicbert 0.167; old 0.127). **Assamese:** IndicNER 0.500 [0.291, 0.732] on 51 sentences, not reliably different from the Hindi model (0.467).
- **Per-language status table regenerated** (`backend/language_status.json`): Hindi, Marathi, Bengali, Tamil, Telugu, Gujarati, Kannada, Malayalam beta (the only missing condition is "no test made by native speakers yet"), Punjabi beta (F1 0.73 < 0.75 as well), Assamese beta (0.50, 51 sentences, wide range), Odia experimental. No language is "stable" until the native-speaker condition is met.
- **Caveats recorded:** in-domain test sets (Hindi falls from 0.827 on Naamapadam to 0.755 on HiNER and 0.601 on MultiCoNER; the other languages have no independent test); silver training labels; ORG is the weakest type (0.57-0.75); offline translation into these languages unmeasured.
- **Recommendation to the owner / mentor:** (1) add an *independent test set* condition to "stable" (the Hindi spread shows why); (2) decide whether Naamapadam's annotators count as native speakers; (3) offer the eight beta languages in the app (language list, one NER model for all of them, status badges), keep Odia hidden, treat Assamese as experimental until a larger test set exists.

### Regional languages offered in the app + GLiNER prepared (2026-11-18)
Owner's decisions (after reading `NEXT_STEPS_WS3-WS8.md`): regional languages first; keep the Hindi model (indicbert, CC0) as the Hindi default; GLiNER may be evaluated again (it had been excluded earlier on the owner's instruction).
- **Backend:** `INDIC_NER_LANGS` (hi, mr, bn, ta, te, gu, kn, ml, pa) route to the one open model; Odia and Assamese stay on the old model and are not offered. Translation errors now say what to do (offline translation exists only for Hindi; the others need Azure). `/api/languages` adds
  `offline_translation` and `azure_configured`. `evaluation/make_language_status.py` marks the nine as offered. Language detection check on real test sentences: 99-100% correct for all nine even for single sentences; Odia has no profile in the detector (it raises), so Odia and Assamese would need a script-based fallback before they could be offered.
- **Frontend:** `src/utils/languages.ts` (names, API loading, badge and note logic) and badges plus a quality note in `HomeScreen.tsx`; `HistoryScreen.tsx` shows the new names. `tsc --noEmit` passes (exit 0); the pure logic was run against the real `/api/languages` data with node (nine languages with beta badges, Odia and Assamese hidden, Marathi note, Bengali Azure note).
  Not built: export columns carrying the language status, and a UI test runner (the frontend has none).
- **GLiNER (evaluation only, Colab):** `evaluation/gliner_adapter.py` makes a GLiNER model look like a pipeline (labels person / organization / location, default threshold 0.5, untuned); `run_all.py --models "name=gliner:<model id>"`; 5 unit tests with a fake `gliner` module. Notebook `WS3_Colab/WS3b_GLiNER_Colab.ipynb`
  scores `knowledgator/gliner-x-base`, `knowledgator/gliner-x-small` and `urchade/gliner_multi-v2.1` (Apache-2.0) on 17 test sets (the Indian ones, Hindi, and de / es / fr / zh MultiCoNER). Not yet run. The `gliner` package is installed only in Colab (the brief's rule 8).
- **Tests:** backend 205+ passing (new: routing, translation error messages, endpoint enrichment); evaluation tests 5 (GLiNER adapter).
- **Not verified live:** an end-to-end run of the app with a Marathi, Bengali and Tamil sentence crashed twice with a segmentation fault while loading the model (0.6-1.6 GB RAM free, 0.6 GB disk free); the model file passes size and sha256 checks, so this is the laptop's memory, not the model.
  The routing is covered by unit tests and the model's accuracy was measured through the evaluation path.
- **Constraints recorded against the brief:** Rule 10 (5 GB free) cannot be met (0.6 GB free). Rule 5: the Hindi default was changed in WS3 before the brief existed; the owner chose to keep it.

### 2026-11-18 - E1 (seen / unseen), annotation artefacts, GLiNER results, and CORRECTIONS to WS2
- **Goal:** brief task A1 / E1: report accuracy on entities a model could have memorised versus entities it has not seen; add GLiNER as a candidate.
- **What was run:** `python evaluation/seen_unseen.py --table english | english-common | english-names | indic` on the saved prediction files (no model was re-run); `evaluation/overlap_check.py` extended; GLiNER-multi run on Colab by the owner (`ws3b_runs`, copied into `evaluation/runs/`, none overwritten). Tables: `evaluation/RESULTS.md`, section "E1".
- **Findings:**
  1. **Annotation artefacts dominate the earlier "seen" figures.** 31% of the Twitter set's gold entities are a bare `@` and 63% of the finance set's are the words "Borrower" and "Lender". Excluding them, the share of gold *names* seen in training is WNUT 2.3%, BTC 14.8%, FIN 28.7% (115 names), not 41.7% / 73.6%.
  2. **Names-only scores** (artefacts removed from gold and predictions): bert-base 0.493 / 0.511 / 0.244; teacher 0.554 / 0.719 / 0.369; student A 0.565 / 0.759 / 0.378; **student B (no teacher) 0.595 / 0.787 / 0.476**; student C 0.524 / 0.691 / 0.342 (WNUT / BTC / FIN).
  3. **Indian languages:** for the seven languages in scripts other than Devanagari there is 0-2% overlap with the Hindi training entities, so their scores are on unseen names (cross-lingual transfer is real). Hindi itself: 78% of test entities are seen and the unseen-subset F1 is 0.56 (Naamapadam) and 0.48 (HiNER) against 0.83 and 0.76 overall.
  4. **GLiNER-multi (Apache-2.0):** 0.03-0.26 on Indian languages and 0.023 on Chinese; **0.55-0.65 on German, Spanish and French against 0.26-0.34 for the unlicensed model** - a candidate licence-clean replacement for those three languages (threshold untuned; MultiCoNER overlap with its training data unchecked). `gliner-x-base` and `-small` failed in Colab; retry notebook `WS3c_GLiNER_X_retry_Colab.ipynb` prepared (installs `gliner[stanza]` and sentencepiece, shows the full error).
- **CORRECTIONS (statements made earlier in this log, in RESULTS.md, the mentor report of 16 November, the plain-language Part 3 guide and the student A model card):**
  - "41.7% of BTC and 73.6% of FIN test entities also occur in training" / "B's BTC 0.808 and FIN 0.759 are largely memorised names": the percentages counted `@` and "Borrower"/"Lender" as seen names. B's inflated scores come mainly from **labelling conventions**, not memorised names (finance F1 0.759 falls to 0.476 without the role words).
  - "The teacher is what generalises (B, with no teacher, is no better than bert-base on WNUT)": **not supported.** B's low WNUT score came from predicting `@`, which WNUT does not label; on names only B is the best of all models on all three sets, and distillation (A) did not beat plain fine-tuning (B) on the same data.
  - Earlier note that other Indian languages' scores are "likely lower on independent text" is partly superseded: for seven languages the test entities are unseen by construction; what is still unmeasured is robustness to other text domains and labelling guidelines.
  - The WS2 gate decision (student A beats bert-base on every set) is unchanged; the choice of student for the default is reopened (see item 4 of the E1 section in RESULTS.md).
- **Not done:** the E1 table for UNER English-EWT (E5: needs the dataset loader and the models, two of which need downloads the disk could not take until the Recycle Bin was emptied); seeds for student B; GLiNER-X results.
- **Tests:** backend 205+ passing; evaluation tests 12 (5 GLiNER adapter, 7 seen/unseen).
- **Housekeeping:** the disk reached 0 GB free during the Naamapadam stream (the Hindi training zip, 82 MB, failed to download); recovered by deleting the IndicNER cache (667 MB) and scratch folders; the owner then emptied the Recycle Bin (1.6 GB freed, 2.6 GB free).

### 2026-11-18 01:35 - GLiNER-X retry results (Colab T4, `ws3c_runs`)
- **Ran:** `knowledgator/gliner-x-base` and `-small` (Apache-2.0, trained on synthetic multilingual data, per model card) zero-shot with the untuned 0.5 threshold, on the Naamapadam sets, HiNER and MultiCoNER (hi, es, fr, de, zh). Full table: `evaluation/RESULTS.md`, section "GLiNER-X".
- **Result:** 0.57-0.79 strict F1 on Hindi, Bengali, Gujarati, Kannada, Malayalam, Telugu and Punjabi without any Indian-language training, against 0.03-0.14 for GLiNER multi. Still 0.05-0.15 below `indicbert-hi` on every one of those, so the default stays `indicbert-hi`. Odia 0.13 and Assamese 0.33-0.38 (51 sentences): unsolved.
- **Failed:** Marathi and Tamil for both sizes (`TypeError`, message not captured in the Colab output); German and French for base. Cause not diagnosed; to be reproduced on Colab with a full traceback.
- **Decision impact:** none on the app. GLiNER-X is recorded as a second open-licence candidate, mainly relevant if the mentor requires a model that was not trained on Hindi data, or for languages where `indicbert-hi` is weak.
- **01:46 - cause of the Marathi/Tamil crash found** (traceback from a Colab diagnostic cell): for 113 of 1,060 Marathi and 57 of 758 Tamil sentences GLiNER-X returned an entity with `start`/`end` = `None`, and the adapter's `int(None)` raised `TypeError`. Single-sentence checks on Marathi and Tamil text worked, so it is not a language problem. Fix in `evaluation/gliner_adapter.py`: recover the span by locating the entity's own text in the sentence (first occurrence not already taken); entities that cannot be found are dropped and counted (`recovered`, `unresolved`, printed by `run_all.py`). New unit test (13 evaluation tests pass). New notebook `WS3d_GLiNER_X_fix_Colab.ipynb` reruns only the four crashed runs (Marathi and Tamil for both models, German and French for base); the bundle was rebuilt. The recovered spans are an approximation (repeated entity texts are assigned in order), and the note line in the Colab output reports how many were affected.
- **01:59 - WS3d rerun done (`ws3d_runs`).** After the adapter fix: Marathi 0.631 / 0.582, Tamil 0.658 / 0.623 (GLiNER-X base / small); German 0.592 and French 0.653 for base. Paired bootstrap against GLiNER multi: German +0.040 [+0.007, +0.073], French +0.045 [+0.021, +0.069], Spanish +0.021 [-0.005, +0.048]; so GLiNER-X base is the better open-licence candidate for de/fr (Spanish: no reliable difference). Against indicbert-hi it is lower on every Indian language (Marathi -0.199, Tamil -0.092). About 3% of the entity spans that came back WITHOUT offsets had to be dropped (span not found) in the four reruns: 0.14-0.93% of all predicted entities per run, worth at most +0.001 to +0.007 F1 (correction of wording, 2026-11-18 13:05). Hindi default unchanged. No app change made.

### 2026-11-18 02:18 - WS3 completion, item 1: Hinglish (Hindi in English letters), stage 1 of 2
- **Goal:** the brief's step 3.5 / log 3.4: detect Romanized Hindi and find the best way to read it; the earlier work had five sentences and no test set.
- **Test set built:** `evaluation/hinglish/hinglish_sentences.txt` (125 sentences; see the correction below: 182 entities, 11 without entities), frozen in `MANIFEST.json` as dataset `hinglish` by `evaluation/make_hinglish_set.py`. **Written by the assistant, not by native speakers**, so every number from it is provisional until a Hindi speaker reviews the labels. Test use only. It is entity-dense and news-like; real chat text has more function words.
- **Detector (`backend/hinglish.py`, not yet wired into language detection):** a text is Romanized Hindi when at least 85% of its letters are Latin and at least 2 words, and at least 20% of all words, come from a list of unambiguous Hindi function words (hai, ka, ki, mein, nahi, kya ...). Words that are also English/Spanish/French/German words (to, the, me, main, par ...) are excluded. Thresholds were fixed before scoring.
  - First version of the word list: recall 100/125 (80.0%) on the test set; 0 false positives in 7,010 negatives (English tweets BTC and WNUT, English Wikipedia, German, Spanish, French).
  - After looking at the 25 misses I added about 40 more function words (ne, ji, naya, liya, kaam ...). **That change was tuned on the same test set**, so 122/125 (97.6%) is an optimistic figure. To check, 40 fresh sentences (`hinglish_detect_holdout.txt`) were written before the extension was run: 39/40 with the first list, 40/40 with the extended list. False positives still 0/7,010. langdetect called 0 of the 125 Hinglish sentences Hindi.
  - Limits: single-marker short messages (for example "kya haal") are not detected by design; text of mixed English and Hinglish with few function words is missed; Roman-script Marathi, Bengali etc. is not handled.
- **Candidate fixes prepared, not yet scored:** `evaluation/make_hinglish_deva.py` transliterates each word to Devanagari with Azure Translator (word by word, so the tags stay aligned; only the invented test sentences were sent) into dataset `hinglish_deva`. Notebook `WS3e_Hinglish_Colab.ipynb` scores on the T4: Davlan (today's behaviour), the English bert-base, indicbert-hi on the raw text, GLiNER-X base, GLiNER multi, indicbert-hi on the Devanagari text, GLiNER-X base on the Devanagari text. IndicXlit (the plan's transliterator) needs fairseq, which does not install reliably on current Colab Python, so Azure transliteration stands in for it; the trade-off is that it needs the Azure key.
- **Tests:** `backend/tests/test_hinglish.py` (5), `evaluation/tests/test_hinglish_set.py` (3); all backend/evaluation/training tests pass.
- **Next (stage 2):** run WS3e, compare, choose a pipeline, wire detection into `/api/detect-language` and NER routing, add unit tests and the UI note.

### 2026-11-18 02:35 - WS3 completion, item 1: Hinglish, stage 2 (results, correction, wiring)
- **Correction to stage 1:** ten lower-case "chat style" sentences in the test set were saved without entity markup, so they counted as having no entities (164 entities instead of 182; the stage 1 note above that says "20 without entities" is wrong, the set has 11). Found because the Hindi model's "extra" predictions on them were obviously correct (amit, neha, delhi). The file was fixed and the Colab predictions were rescored (`evaluation/rescore_hinglish.py`); the manifest hash was updated. First-pass scores before the fix were lower for every model (Hindi model 0.924 instead of 0.939).
- **Result (ws3e_runs, strict F1, 125 sentences, rescored):** indicbert-hi on the raw English-letter text 0.939 [0.907, 0.966]; after Azure transliteration to Devanagari 0.901; GLiNER-X base 0.846 (raw) / 0.561 (transliterated); Davlan, what the app did before: 0.714; English bert-base: 0.656. Hindi model minus Davlan +0.225 [+0.158, +0.287]. Full table and caveats: `evaluation/RESULTS.md`, section "Hinglish". The labels were written by the assistant and need native-speaker review before the numbers are quoted as final.
- **Decision (no transliteration):** the Hindi model reads English-letter Hindi directly; transliterating first adds a dependency on Azure for no reliable gain.
- **Found while testing translation:** Azure Translator with `from=hi` returns English-letter Hindi unchanged and without any error (silent failure); `from=hi-Latn` translates it correctly. Checked live through `azure_translator.py`.
- **Wired into the app (`backend/main.py`):** `detect_language` returns `hi` for Romanized Hindi (word-list rule in `backend/hinglish.py`) so NER uses the Hindi model; `/api/detect-language` also returns `romanized: true/false`; `_translate_piece` switches the source to `hi-Latn` for such text (also when the user picked Hindi by hand); the offline model and MyMemory are skipped for it (MyMemory previously had no readiness check at all); Google already falls back to auto-detection. 6 new tests in `backend/tests/test_hinglish_routing.py`; backend, evaluation and training suites all pass.
- **Not done:** native-speaker review of the Hinglish labels; a UI hint for `romanized` (the field is returned, the front end does not show it); Roman-script versions of the other Indian languages; a larger, real-world Hinglish test set (the plan's in-house gold set); the live end-to-end run of the app (RAM).

### 2026-11-18 02:49 - WS3 completion, item 2: Russian, Arabic, Japanese NER (stage 1: data and notebook)
- **Test sets frozen** (`evaluation/foreign_data.py`, entries added to `MANIFEST.json`; `download_data.py` now builds them too):
  Universal NER v1 PUD test sets for Russian, German and Chinese (1,000 parallel sentences each; the Chinese PUD set is in Traditional characters), Universal NER Chinese GSDSIMP test (500, Simplified), ANERcorp CAMeL Lab test split for Arabic (924 sentences, 24,996 words: 12 fewer than the official 25,008, from the mirror's sentence split), stockmark Japanese Wikipedia NER (5,343 sentences, all used as test, one token per character). Licences: CC-BY-SA-4.0 (UNER, ANERcorp), CC-BY-SA-3.0 (stockmark).
  - Universal NER has no Japanese set (the brief assumed one). **Corrected 2026-11-18 14:45: wrong.** UNER Japanese-PUD exists on GitHub (`UNER_Japanese-PUD`); only the Hugging Face loader script does not list it. It is now frozen as `uner_ja` (1,000 sentences).
  - ANERcorp's official download requires a Google Form with personal details, so it was not used; the mirror `asas-ai/ANERCorp` has damaged text (the letters ح and ف are broken bytes), so `KFUPM-JRCAI/ANERcorp_experimental` (clean, same sentences) is used instead.
  - Japanese type decision (made once): persons -> PER; companies, political and other organisations -> ORG; places and facilities -> LOC; products and events not scored.
- **Scorer change:** predicted labels are now normalised (`PERS` -> `PER` etc., `eval_ner.LABEL_ALIASES`); before, a model that says `PERS` (the CAMeL Arabic model) would have had every person silently dropped.
- **Candidates and licences checked:** `Davlan/xlm-roberta-base-ner-hrl` (AFL-3.0, an OSI open-source licence; same size as the current model; trained on news in 10 languages, including ANERcorp for Arabic with an unstated split, so its Arabic score may include training sentences), `universalner/uner_all` (MIT, XLM-R large; trained on Universal NER train sets, so `uner_zhs` is in-domain for it), `CAMeL-Lab/bert-base-arabic-camelbert-mix-ner` (Apache-2.0; trained on the ANERcorp CAMeL train split, so the test split is held out), GLiNER-X base and GLiNER multi. Not used: `tsmatz/xlm-roberta-ner-japanese` (trained on the whole stockmark set, so it cannot be tested on it); Babelscape WikiNEuRal (non-commercial licence).
- **Notebook:** `WS3f_Russian_Arabic_Japanese_Colab.ipynb` (bundle rebuilt, 1.8 MB; clean-room check of the bundle passed for all new sets). It also scores `hrl_base` on MultiCoNER de/es/fr/zh, because it is a possible licence-clean replacement for the current model (item 3, a mentor decision; measurement only).
- **Tests:** `evaluation/tests/test_foreign_data.py` (5); all backend, evaluation and training tests pass.

### 2026-11-18 03:22 - WS3 completion, item 2: Russian, Arabic, Japanese NER (stage 2: results)
- **Ran** (`ws3f_runs`, 29 of 30 files; GLiNER multi produced none, as in the Hinglish run): the current model, `Davlan/xlm-roberta-base-ner-hrl` (AFL-3.0), `universalner/uner_all` (MIT), `CAMeL-Lab/bert-base-arabic-camelbert-mix-ner` (Apache-2.0, Arabic only) and GLiNER-X base on the six new test sets; hrl_base also on MultiCoNER de/es/fr/zh. Full table: `evaluation/RESULTS.md`, section "Russian, Arabic, Japanese".
- **First measurements for these languages with the current model (no licence):** Russian 0.488, Arabic 0.493, Japanese 0.346, German 0.514, Chinese 0.455 / 0.434 (strict F1, ordinary text).
- **Main finding:** `Davlan/xlm-roberta-base-ner-hrl` (open licence AFL-3.0, same size and labels) is better on every set: +0.25 to +0.32 on ordinary text (Russian 0.740, Arabic 0.812, Japanese 0.637, German 0.821, Chinese 0.775 / 0.709) and +0.05 to +0.25 on lower-case MultiCoNER; all intervals above zero. Its Arabic score may include training sentences (ANERcorp split unstated); the held-out CAMeL Arabic model scores 0.828, so the level is plausible.
- **Recommendation for the owner and mentor (item 3, not acted on):** replace the unlicensed multilingual model with `Davlan/xlm-roberta-base-ner-hrl`. It removes the release blocker and improves every measured language. Per-language specialists add at most +0.02 to +0.07 (Arabic camel_ar, Japanese GLiNER-X, Simplified Chinese uner_all) and are not needed for a first release.
- **App change (no behaviour change):** `NER_MODEL_MULTI` can now be set in `backend/.env` like `NER_MODEL_HI` (helper `_env_model`; default unchanged; documented in `.env.example` with the numbers); 1 new test. All tests pass.
- **Not measured:** hrl_base on Odia and Assamese (they use `NER_MODEL_MULTI` today) and on the other Indian languages; Japanese and Russian with native-speaker tests; GLiNER multi on these sets.

### 2026-11-18 12:50 - WS3 completion, items 5 and 6, and WS3 closed
- **Item 5, Hindi latency (E3):** `bench_latency.py` gained `--lang hi` (texts from the frozen Naamapadam + HiNER test sentences; the Hindi model is timed through the app's `run_ner`) and `--merge` (run the sizes one at a time; a slow machine cannot finish all three in one 10-minute command). Results: batch 1 p50/p95 402/617 ms (~200 chars), 1,971/2,463 ms (~2,000), 14.3/17.0 s (~20,000); batch 32: 263/363 ms, 1,418/1,582 ms, 12.8/16.2 s; cold start 20-26 s; 1.12 GB on disk. English bert-base in the same session: 283/444 ms and 1,566/2,094 ms, so Hindi is about 25% slower on medium texts. The protocol was reduced (30 x 3 calls for short/medium at batch 1, fewer for long and batch 32) and only about 0.6 GB RAM was free during the runs (paging), so the numbers are pessimistic. Table: `evaluation/RESULTS.md`, "Hindi NER latency".
- **Item 6, live end-to-end:** new `evaluation/e2e_live.py` drives a running backend over HTTP. Run against uvicorn with a throw-away SQLite file and MongoDB database `annotationtool_e2e` (dropped afterwards; the user's data was not touched): **38/38 checks passed** (languages list, sign-up/login, detection + NER + Azure translation for nine Indian languages and Hinglish, save/list/export, a Hindi document job). One expected name missed (Bengaluru in Kannada); entity spans include case endings in the agglutinative languages ("in Pune"); first Hindi request 24.7 s (model loaded on first use). Server log: no errors. The browser UI was not driven.
- **WS3 is closed for the agreed scope** (Hindi first, then the regional languages, plus Hinglish, Russian/Arabic/Japanese measurement, latency and a live check). Open items carried forward, all decisions or larger efforts:
  1. **Mentor decision:** switch `NER_MODEL_MULTI` to `Davlan/xlm-roberta-base-ner-hrl` (AFL-3.0; better on every measured language; removes the release blocker).
  2. **Mentor decision / no open model:** Odia (best 0.27) and Assamese (51-sentence test); Odia also lacks language detection.
  3. Native-speaker review of the Hinglish test set and an independent (in-house) test set for every language; until then no language can be "stable".
  4. Case endings inside entity spans for agglutinative languages (a display issue; could be addressed by a suffix-stripping step, not attempted).
  5. Hindi model speed: no ONNX export tried; adding `ner_hi` to `PRELOAD_MODELS` (the option already exists; the default preloads only `ner_en`) removes the 25 s first-request delay at the cost of about 1 GB of RAM from startup.
  6. GLiNER multi produced no output in the last two Colab runs (not investigated; not needed).

### 2026-11-18 14:05 - Review of the new instructions (pasted brief + MODELS_AND_DATASETS_RESEARCH.md), disk fix, item 5 status
- **Review notes (agreed with the owner before starting):** (1) the brief's reason for skipping student B ("teacher effect is clear, WNUT 0.490 vs 0.558") is the claim E1 overturned (B's 0.490 comes from tagging a bare "@"; names-only B 0.595 > A 0.565); skipping B's seeds is a scheduling choice, not a finding. (2) The GLiNER-X entities "dropped" by the adapter are 0.14-0.93% of predictions (at most +0.007 F1), not 3%; my earlier wording was wrong and is corrected in RESULTS.md and above. They came back with NO character offsets, so offset snapping cannot place them; better text matching is possible on Colab, low priority. (3) Our MultiCoNER scores use the validation split as the test set, so a threshold must be tuned on MultiCoNER train, not validation. (4) The research file adds `whoisjones/otter-cross-mmbert` (Apache-2.0) as a single-model Davlan replacement and warns that the Naamapadam Odia and Assamese test sets are **silver** (machine-projected): the "no open model works for Odia" verdict is withdrawn until human-labelled tests (IL-NER Odia, GUIT-AsTourNE) are scored.
- **Disk:** C: was down to 0.55 GB (the IndicNER download is stored twice because Windows has no symlinks). The Hugging Face cache (3.0 GB) was moved to `D:\huggingface` (182 GB free), `HF_HOME` set for the user account and in `backend/.env`. C: back to about 3 GB free.
- **Proposed model memory limit (for item 3, not implemented yet):** `NER_MAX_MODELS=2` (least-recently-used eviction of NER pipelines); a model larger than 1.5 GB on disk (GLiNER-X base) clears the others first; translation models a separate limit of 1. Basis: 0.9-1.0 GB resident per model measured today, about 0.6 GB free RAM with VS Code open, 20-30 s reload cost.
- **Item 5: WS3 close-out list, status on 2026-11-18:**

| item | status |
|---|---|
| Licence blocker for the 7 non-Indian languages (Davlan, no licence) | **Not done.** Measured candidates (hrl_base AFL-3.0, uner_all MIT, CAMeL Arabic Apache-2.0, GLiNER-X Apache-2.0); `NER_MODEL_MULTI` is now a setting; default unchanged (mentor). Otter and the per-language specialists still to test (R4, Colab). |
| Russian / Arabic / Japanese measurement | **Done** (UNER PUD ru, ANERcorp ar, stockmark ja; WS3f). No native-speaker or second test set yet. |
| RAM: lazy loading | **Partly.** Models already load on first use; there is no eviction, so memory grows with each language used. LRU limit proposed (above), to be built with item 3. Disk problem solved (cache on D:). |
| Live test | **Done** for the API (38/38 checks, 9 Indian languages + Hinglish, save/export, document job). The browser UI was not driven. |
| Hindi latency | **Done** (reduced protocol; RAM-starved laptop, so pessimistic): about 2.0 s per 2,000 characters, 25% slower than English. |
| Odia / Assamese script detection | **Not done.** langdetect has no Odia or Assamese profile (Odia raises an error). Fix planned as R1 (Unicode-script router + GlotLID). |
| Odia / Assamese NER | **Verdict withdrawn:** the Naamapadam test sets for both are silver; re-measure on IL-NER Odia and GUIT-AsTourNE (R2). |

### 2026-11-18 14:25 - Item 4 (Indian-language table) and item 2 (E5, English-EWT) done
- **Item 4:** found that the app-style evaluation path was unfair to IndicNER (its uncased tokenizer strips Indian vowel signs, so reported character offsets do not cover whole words). New `evaluation/word_level_eval.py` scores word by word (first sub-word label), reproducing IndicNER's published numbers within 0.01 (Hindi 0.828, Bengali 0.798, Marathi 0.805, Tamil 0.734, Telugu 0.814). indicbert-hi scores identically on both paths. Even scored fairly, IndicNER is tied with indicbert-hi on Hindi-Naamapadam, Hindi-MultiCoNER, Bengali and Tamil and 0.016-0.044 below it on HiNER, Marathi, Telugu, Gujarati, Kannada, Malayalam and Punjabi (paired bootstrap). **Best permissive model per language = indicbert-hi for all nine gold-tested languages**; Odia and Assamese undecided (silver tests). Every earlier IndicNER number in RESULTS.md was produced through the pipeline path and is too low; the new section says so. Table: RESULTS.md, "Indian languages: best permissive model per language".
- **Item 2 (E5):** `uner_en_ewt` added to `foreign_data.py` / `MANIFEST.json`; `seen_unseen.py` now includes it in the English tables. Strict F1: bert-base 0.703, teacher 0.793, A 0.714, B 0.771, C 0.726. A is not reliably better than bert-base (+0.011 [-0.015, +0.034]); B is +0.068 [+0.045, +0.094] and within 0.022 of the teacher. Unseen-subset and common-unseen-sentence columns added. **The English-default candidate is student B, not A**; both were trained with FIN (licence unverified), so B-noFIN and A-noFIN with 3 seeds each are needed (not yet trained; for the next Colab notebook). Student A's model card updated.
- **Disagreement with the pasted brief, recorded for the mentor:** the brief skips student B as "an ablation, not a candidate". On the fair English test (EWT) and on names-only E1, B is the best small model. Recommend training B-noFIN (3 seeds) in the next Colab run rather than skipping B.

### 2026-11-18 14:45 - Two Colab notebooks prepared (not yet run)
- **`WS2_Colab/WS2b_noFIN_Seeds_Colab.ipynb` + `ws2b_bundle.zip`:** trains `A_noFIN_distill` and `B_noFIN_plain` (CoNLL + WNUT + BTC, no FIN), seeds 0, 1, 2; best checkpoint chosen on a dev file with no FIN sentences (1,997 WNUT + BTC sentences); then scores all six on WNUT, BTC, FIN and English-EWT on the GPU. `colab_runner.py` has the two new experiments, run only when named (the original WS2 notebook still runs only A-D). Clean-room check passed (bundle unpacked in an empty folder; dry run lists the six runs with the right sources and dev file; all four test sets load and match the manifest).
- **`WS3_Colab/WS3g_Replacement_Models_Colab.ipynb` + rebuilt `colab_eval_bundle.zip` (2.5 MB):** items 1 and 3 of the brief and research R4. Fixed-label models: Davlan and hrl_base on WikiANN fr/es (first 3,000 test sentences, cased, silver) and UNER Japanese-PUD; uner_all on Japanese-PUD; CamemBERT-with-dates (fr), bert4ner (zh), CAMeLBERT-MSA (ar), llm-book (ja, on PUD only). Zero-shot models (Otter, GLiNER-X base and small, GLiNER multi) run once at threshold 0.1 on the MultiCoNER TRAIN tuning samples and on all test sets, so `evaluation/tune_threshold.py` can choose the threshold on the tuning samples afterwards without re-running. Improved adapter re-run on the four sets that lost entities.
- **New frozen data:** MultiCoNER train samples `mc_de_tune`, `mc_es_tune`, `mc_fr_tune` (600 sentences each, every k-th, role "tune"), WikiANN fr/es test and dev, UNER Japanese-PUD. All earlier manifest hashes unchanged (checked).
- **Code:** `gliner_adapter.py` handles Otter (`otter:` prefix; `trust_remote_code` with the revision pinned to 8729188e) and finds offset-less entities by case-folded and whitespace-flexible matching, printing the ones it still cannot place; `bootstrap.counts_per_sentence` takes a `min_score`; new `tune_threshold.py`; `eval_ner.LABEL_ALIASES` maps the Japanese stockmark type names. 6 new tests; all suites pass.
- **Proposed memory limit** `NER_MAX_MODELS=2` still to be implemented together with wiring any chosen model.

### 2026-11-20 00:05 - Results of WS2b (English without FIN) and WS3g (replacement models), items 1 and 3 done
- **Runs:** `ws2b_runs` (24 files: A_noFIN and B_noFIN, seeds 0-2, on WNUT/BTC/FIN/EWT) and `ws3g_runs` (67 files). Missing from WS3g: the Japanese llm-book model and GLiNER multi produced no files (errors not captured; a Colab screenshot is needed to diagnose; neither is needed for a decision).
- **English (WS2b):** B_noFIN English-EWT 0.762 +- 0.009 over 3 seeds (every seed +0.052 to +0.069 over bert-base, all intervals above 0), equal to B-with-FIN within seed spread; names-only WNUT 0.590, BTC 0.792. A_noFIN 0.742 +- 0.017. **Recommendation for decision 1 (English default): B_noFIN**, seed chosen on validation F1 (training_log.json in Drive `ws2b_results`), after the owner confirms the CoNLL / WNUT / BTC licences (CC-BY-4.0 for WNUT and BTC, attribution needed).
- **Zero-shot thresholds** chosen on MultiCoNER train samples (never test): Otter 0.25 (tuning F1 0.683 vs 0.646 at 0.5), GLiNER-X base 0.70 (0.678 vs 0.646), GLiNER-X small 0.60 (0.593 vs 0.586). Effect on test sets at the tuned value vs 0.5 (paired): Otter +0.027 to +0.097 on 9 sets (Russian +0.097), -0.010 / -0.005 on WikiANN fr / es, n.s. on mc_fr, mc_zh, Arabic; GLiNER-X base +0.007 to +0.071 on 11 sets (Japanese PUD +0.071), n.s. on mc_de, Arabic, Chinese PUD; GLiNER-X small mostly +0.002 to +0.034, -0.017 (n.s.) on mc_de.
- **Item 3 (GLiNER-X for de/fr/es):** after tuning it beats GLiNER multi and the current model on every human-labelled set (cased German PUD 0.777, MultiCoNER de/es/fr 0.608/0.693/0.683), but **Otter (Apache-2.0, 309M) is equal or better on 12 of 13 test sets** at a smaller size, so GLiNER-X is not wired. The brief's condition ("if it still beats GLiNER multi and Davlan, wire it") is met only against Davlan outside WikiANN, where Davlan is in-domain.
- **R4 (replacement for the unlicensed model):** no single winner. Cased edited text: hrl_base best or tied (de 0.821, ru 0.740, ja-PUD 0.718, zh-Trad 0.775). Lower-case and Wikipedia-style text: Otter (MultiCoNER de/es/zh 0.642/0.700/0.651, WikiANN fr/es 0.702/0.716 among open models, stockmark ja 0.731). Specialists: CamemBERT-with-dates for French lower-case (0.752), CAMeLBERT-MSA for Arabic (0.843). Every open model beats the current one on every human-labelled set (+0.25 to +0.49).
- **Item 1:** improved offset matching recovered no additional entities (identical predictions in all six re-runs). Closed.
- **Not wired yet:** any replacement model, and the `NER_MAX_MODELS=2` memory limit; both wait for the owner's choice between (a) hrl_base as a one-model drop-in, (b) Otter (needs `trust_remote_code`, pinned revision, about 1.2 GB RAM), (c) per-language routing (hrl_base / Otter / specialists) with the memory limit.

### 2026-11-20 06:15 - Documents consolidated: one report, one guide, one technical record
- **Mentor report:** `major/Project_Report.pdf` (version 1.0, 8 pages; source `_guide_source/build_project_report.py`), with a change history, a decision register (D1-D10), a corrections register and current results. It replaces and contains the content of: Project_Progress_Report (29 Oct), Progress_Report_Accuracy_and_NER_Issue (30 Oct), Project_Report_Pipeline_Workflow_Results (15 Nov), Mentor_Report_WS0-WS2_and_Decisions (16 Nov), Indian_Regional_Languages_Assessment (17 Nov), Correction_Note_E1 (18 Nov), Mentor_Update_2026-11-20. Those PDFs and their builder scripts were deleted (OneDrive keeps deleted files in its recycle bin for 30 days). References to them in older log entries are historical.
- **Plain-language guide:** `major/Plain_Language_Guide.pdf` (version 1.0, 25 pages, 6 chapters; source `_guide_source/build_plain_guide.py`). Replaces WS0_Explained_for_Fullstack_Developers and Plain_Language_Guide_Part1-4 (deleted). WS0's chapter was recreated from its PDF text (its source was not kept); chapter 6 (after WS3) is new. `build_guide_part1-4.py` are now chapter sources only.
- **Technical record:** IMPROVEMENT_LOG.md (this file) and evaluation/RESULTS.md. The six small result tables in evaluation/ (ner_btc_fin, translation_local_zh_ar_ja, ws1_*) were merged into RESULTS.md Appendix A and deleted; translation_results.md was empty and was deleted. eval_translation.py's example output path changed accordingly.
- **Rule from now on:** update these documents (add a change-history row and bump the version) instead of creating new report files.
- Test suites: 253 tests (backend 220 with 2 skipped, evaluation 26, training 7); one backend test (empty-file upload) failed once and passed in three re-runs: flaky, not investigated.

### 2026-11-21 16:10 - Change of direction (mentor) and a team task brief
- **Mentor's guidance (reported by the owner, 21 Nov 2026):** making the models more accurate is a separate research topic; the project must deliver an automated annotation tool that is open source, properly hosted and works for every task. Research items (plan R2-R9, most of WS4-WS5) become future work; WS6-WS8 (features, reliability, release) become the main work.
- **New maintained document:** `major/Team_Task_Brief.pdf` (version 1.0, 4 pages; source `_guide_source/build_team_tasks.py`) for the teammates: why the plan changed, the project in one minute, working rules, a task table and task cards. Teammate tasks, in order: T1 review/correction screen, T2 CoNLL/BIO and JSONL export, T3 user testing, T4 native check of the Hinglish test set (start here); T5 bulk upload, T6 Docker, T7 OCR (next). Internal tasks kept by the owner: M1 model memory limit, M2 script-based language detection, M3 flaky test, M4 licence-clean models (after the mentor's decision), M5 offline translation for all Indian languages, M6 persistent jobs.

### 2026-11-21 16:20 - Code uploaded to GitHub (pull request, not merged)
- Repository: Astha222/Language-Annotation-Tool-with-NER-and-ML-Translation (public; last change before this: 4 Oct 2026). Pushed branch `improvements-oct-nov-2026` from a fresh clone on D:\repos\annotation-tool (the OneDrive folder is not a git repository) and opened **pull request #1** into `main`: 93 files, 82 new, 11 updated, none deleted; commit 5a8f95e, authored with the GitHub noreply address (the personal email stays private).
- Before the upload: example paths with the local Windows user name in the Colab notebook texts replaced by `<your folder>`; `.gitignore` now keeps `evaluation/data/MANIFEST.json` (checksums) and ignores `evaluation/runs/` (saved predictions, 107 MB). A first version put comments at the end of `.gitignore` lines, which git does not support (the rules silently failed); fixed before committing. No secrets, `.env`, databases or test data were uploaded (checked). All suites passed from the clean clone (backend 220 with 2 skipped, evaluation 26, training 7).
- Not merged: the repository owner (Astha) or Muskan merges after review. Future changes: update the clone on D:, commit on a branch, open a pull request.
- **2026-11-21 16:28 merged:** pull request #1 merged into `main` by muskan-424 (merge commit 345fcf8). GitHub CI passed on it (backend on Python 3.11 and 3.12, frontend). Copilot's automatic review did not run (its quota was used up). The D: clone is on the updated `main`.

### 2026-11-21 16:45 - M1-M3: NER memory limit, language detection by script, flaky upload test
- **Working copy moved:** from now on the project is developed in the git clone `D:\repos\annotation-tool` (branch per task, pull request into `main`). The OneDrive folder is an old snapshot (OneDrive and git do not mix well, and copying OneDrive over the clone would erase teammates' merged work). `.env`, test data and saved predictions were copied into the clone; git ignores them.
- **M1 memory limit (`NER_MAX_MODELS`, default 2):** at most two NER pipelines stay loaded (about 1 GB each); the least recently used is unloaded when a third is needed and reloaded on demand (20-30 s). Loading is serialised so two requests never load the same model twice; `/health/models` lists the loaded models in use order and the limit; a startup warning when `PRELOAD_MODELS` asks for more NER models than the limit. `.env.example` documents it. 5 new tests (eviction order, reuse, 0 = unlimited, health report, four concurrent requests load once).
- **M2 language detection by script (`backend/script_lang.py`):** Odia, Punjabi, Gujarati, Tamil, Telugu, Kannada and Malayalam are decided by their script; Bengali script is Assamese when it contains ৰ or ৱ, else Bengali; Devanagari goes to langdetect (hi / mr / ne) with Hindi as fallback; other scripts unchanged. New `evaluation/eval_language_id.py` (19,365 sentences from 24 frozen test sets, first 1,000 per set): **Odia 0% -> 99.9%, Assamese 0% -> 92.2%** (the 3 misses are Assamese sentences without ৰ/ৱ, read as Bengali), every other set unchanged (no regression); overall 90.2% -> 96.2% (that includes Hinglish 0% -> 97.6% from 18 Nov). 5 new tests.
- **Finding (open):** langdetect is weak on short English: only 76.4% of English-EWT sentences and 89.3% of WNUT-2017 sentences are detected as English (wrong answers: German, Tagalog, none). Short English input with "auto" language may therefore get the multilingual model. Candidate fix: GlotLID or a minimum-length rule; not done.
- **M3 flaky test:** the failure (upload of a whitespace-only file, once, in the OneDrive folder) could not be reproduced (300 uploads in a row: all correct). Plausible cause fixed: the temporary upload file was deleted in a `finally` block, and on Windows a scanner or sync tool can lock a just-written file, so a failed delete replaced the real 400 answer with a server error. The delete is now guarded (logged; `_purge_old` removes leftovers later). New test simulates the locked file; it fails without the fix and passes with it.
- **Tests:** backend 231 (2 skipped), evaluation 26, training 7; all pass.

### 2026-11-23 16:47 - M5: offline translation for all 11 Indian languages
- **What:** `backend/local_translator.py` now serves English <-> Hindi, Marathi, Bengali, Assamese, Odia, Punjabi, Gujarati, Tamil, Telugu, Kannada and Malayalam with the two pinned IndicTrans2 distilled models already used for Hindi. One model per direction serves every Indian language (the language is a per-sentence tag), so all 11 cost the same memory as Hindi alone (about 0.9 GB per direction; `LOCAL_MT_MAX_LOADED=2` keeps both). Indian <-> Indian and Indian <-> European pairs pivot through English. `LOCAL_INDICTRANS=0` restores the old behaviour (Hindi via Marian, other Indian languages Azure only). `/api/languages` now reports `offline_translation: true` for all 11.
- **Bug fixed:** `indic-nlp-library-itt` 0.1.1 defines `DevanagariNormalizer.NUKTA` as the text `\u093C`, so normalising ऱ, ऩ, ऴ, क़ ... wrote a literal backslash escape into the model input; seen as `farmers\ u093C` in a Marathi round trip. Patched in `backend/indic_processor.py`; regression test fails without the patch and passes with it.
- **Laptop environment:** model loading failed with `operator torchvision::nms does not exist`: Windows Smart App Control blocks torchvision's `_C.pyd` (`WinError 4551`); a matching CPU wheel did not help. torchvision is not used by the project and was uninstalled from the user's Python (reinstall with `pip install torchvision` if another project needs it). README troubleshooting note added.
- **Measured** (`evaluation/eval_translation.py`, WMT24++ codes added for bn, gu, kn, ml, mr, pa, ta, te): offline vs Azure chrF++ on the same 40 segments: hi 35.2/36.4, mr 45.7/43.7, bn 41.2/45.2, gu 53.4/45.6 (Azure 2 failures), pa 54.8/50.2, ta 47.1/44.6, te 47.0/45.9, kn 57.6/56.1, ml 46.7/49.2. Offline speed 7-34 chars/s on this CPU (RAM-starved). Odia and Assamese not measured (no WMT24++ set); round-trip check fine for all 11. Table: RESULTS.md "Offline translation for the Indian languages". `make_language_status.py` records these as translation status "beta" (no agreed translation thresholds yet); `backend/language_status.json` regenerated (NER entries unchanged).
- **Tests:** local translator tests rewritten for shared models (all 11 supported, one model per direction, the language tag reaches the model, switched-off mode); two tests that used Bengali as the "no offline model" example now use Korean; processor tests for the nukta bug and all 11 scripts. Backend suite passes.

### 2026-11-23 18:38 - M6: document jobs survive a server restart
- **Before:** job state lived only in a Python dict; a restart (crash, deploy) lost every job, and the page then showed "Job not found (the server may have restarted)". The uploaded document text was already on disk.
- **Now:** a `jobs` table (`JobDB`) mirrors every job. Status changes are written at once, stage/progress at most every 2 s (`JOB_SAVE_INTERVAL`); a failed write is logged and never stops the job. At startup (`lifespan` -> `recover_jobs()`) jobs that were queued or running are restarted once from their saved document (`MAX_JOB_ATTEMPTS = 2`, to avoid a crash loop); jobs that cannot be restarted (document expired, or already restarted) are marked failed with a clear message. `GET /api/jobs/{id}` falls back to the table for finished jobs; new `GET /api/jobs` lists the user's 10 most recent jobs (for reconnecting the page after a reload); cancelling a job that is not running is a harmless no-op; old rows are purged with the documents (6 h). `DOC_DIR` is now configurable (Docker volume).
- **Live check** (real uvicorn server, throw-away SQLite/Mongo/DOC_DIR, offline translation English -> Hindi): job started, server killed with `Stop-Process -Force` while translating (saved row: running, progress 0.168, attempts 1), server restarted: log "Unfinished jobs after restart: 1 restarted, 0 marked failed", job finished 64 s later (12 entities, Hindi translation, row: done, attempts 2), `GET /api/jobs` listed it. With models loaded, job-status requests during a job took median 12 ms, max 22 ms; right after the restart one status request took over 30 s while the job loaded two models on this RAM-starved laptop (about 0.6 GB free): a model-loading effect, not the job saving.
- **Tests:** 7 new (`tests/test_job_persistence.py`: finished job readable after a restart, saved row follows the job, interrupted job restarted once, not restarted twice or without its document, list shows only my jobs newest first, cancelling a finished job, progress writes throttled); the test setup clears saved jobs between tests. Backend 244 tests pass.
- **Not done:** the front end does not yet call `GET /api/jobs` to reconnect after a page reload (it keeps the job id in memory); a small front-end change for the teammates' task list.
- **CI fix (19:17):** the first CI run failed on Python 3.12 with "database is locked": a document job left running by one test kept saving its progress (new in M6) while the next test's setup cleared the jobs table. The test setup now cancels running jobs and waits for their threads after every test, and the app's SQLite connections wait up to 30 s for a lock instead of the default 5 s (several threads write in production too). Three local full runs pass.

### 2026-11-23 19:29 - Team results: T4 (Hinglish review) applied, T3 (user testing) recorded
- **T4, Hinglish test set review (Aastha Jaiswal, 22 Nov):** all 125 sentences judged plausible informal Hinglish; 1 label changed (line 112: "[Karnataka sarkar|ORG]", the state government, instead of "[Karnataka|LOC] sarkar"). Her note says the review was prepared with ChatGPT assistance, so it is recorded as a partly AI-assisted human review. She had uploaded the files directly to `main` and removed them (commits 155f490, 22cd4ba, a62378b); the reviewed file is identical to the copy she later put in the project folder. Applied in `evaluation/hinglish/hinglish_sentences.txt` (header updated), test set and Devanagari copy re-frozen (MANIFEST hash changed; still 182 entities), the six saved Colab runs rescored (`rescore_hinglish.py`): indicbert-hi raw 0.939 (unchanged: it tagged "Karnataka" as ORG, a type error before and a boundary error now), the other models -0.005 to -0.006; indicbert-hi raw minus the transliterated route +0.043 [+0.001, +0.089], now just above 0. README and RESULTS updated.
- **T3, user testing (report `T3_User_Testing_Report.docx` in the project folder):** 5 testers completed the tasks (register, analyse English text, upload an Indian-language document, find it in History, export to Excel, one free action). Each finding came from 1 of 5 testers: (1) slow Hindi file analysis, wants clearer progress feedback; (2) no text-to-speech for the translation; (3) no PDF page selection; (4) the "XLSX" label was unclear (use "Excel (.xlsx)"); (5) low contrast in the light interface. No tester was blocked. The report does not record hesitations, errors or timings per task, so these are feature wishes rather than measured problems. Follow-up tasks added to the team brief (T9-T12); (1) is largely the known CPU speed of offline translation, partly addressed by T8 (progress after a reload).

### 2026-11-25 20:10 - D1: English default switched to B-noFIN, and the NER models made configurable (model registry)
- **Decision (owner, on the mentor's guidance):** use the model with the best measured result, now, and keep the system able to change models later, including a newly fine-tuned one. For English the best measured licence-safe model is `B_noFIN_plain` (English-EWT strict F1 0.762 +- 0.009 over 3 seeds; bert-base-NER 0.703; every seed +0.052 to +0.069, all intervals above 0; names-only WNUT 0.590, BTC 0.792; FIN 0.19 is out-of-domain for it). Architecture `distilroberta-base` (Apache-2.0), labels PER/ORG/LOC/MISC like the previous model, so no front-end or label-handling change was needed.
- **Registry instead of constants:** which model serves which language was three constants and an if-expression in `main.py`. It is now data: `backend/ner_models.json` (`models`: source, licence, labels, measured evidence, optional `fallback`; `routes`: `en`, `indic`, `*` and optionally any single language code) loaded by `backend/ner_registry.py`. Changing a default is one line in `routes`; a new or fine-tuned model is one entry under `models` (a Hugging Face id or a local folder). `NER_MODELS_FILE` lets a deployment keep its own models/routes without touching the repository; `NER_MODEL_EN`, `NER_MODEL_HI`, `NER_MODEL_MULTI` still work and now also accept a registry name. A malformed registry file stops the server at startup with the file name and the problem. `python backend/ner_registry.py` prints the routes and checks local folders.
- **Fallback:** the B-noFIN weights are not published yet (they are in the owner's Google Drive, `ws2b_results/B_noFIN_plain_s*/best`). A model that fails to load and has a `fallback` (`english-b-nofin` -> `dslim/bert-base-NER`) is replaced by it, with a log warning, `ner_fallbacks` in `GET /health/models`, and the retry on the next load (the fallback is forgotten as soon as the primary loads). Measured: loading a missing Hugging Face repository raises `OSError` after 1.3 s, so the fallback costs one fast failed lookup per load. Cached NER results are keyed by the model that really answered (`effective_ner_model`), so fallback output never appears under the new model's name. Models without a `fallback` still fail loudly.
- **Unchanged on purpose:** Hindi/Indian-language model, and the model for every other language (`multi-davlan-wikiann`, no licence): decision D2 is still the mentor's. `multi-davlan-hrl` is already in the registry, so D2(a) is a one-line change.
- **Not done / needs the owner:** (1) publish the weights: choose the seed on **validation** F1 from `training_log.json` (not on the test sets), upload to the Hugging Face Hub as `muskan-424/distilroberta-ner-english-b-nofin` (the name in `ner_models.json`; change it if another name is used) with a model card; until then English runs on the fallback and is exactly as accurate as before. (2) Confirm the CoNLL-2003 / WNUT-2017 / BTC licence terms before publishing (listed in THIRD_PARTY_NOTICES). (3) The ONNX export (`NER_ONNX_DIR`) belongs to one specific model: export B-noFIN again if ONNX speed is wanted (INT8 was rejected earlier; fp32 is identical in output); an old bert-base export must not stay configured.
- **Tests:** 15 new in `tests/test_ner_registry.py` (bundled file valid and every route/fallback names a model, overrides by name/id/folder, user file adds a model and a per-language route, broken file fails loudly, per-language route beats the group, fallback when the default cannot load, no fallback when it loads, no fallback for models without one, fallback forgotten when the primary loads again, cache key follows the model that answered); two old tests rewritten (`_default_ner_model` / `_env_model` no longer exist); `conftest.py` blanks the NER settings so a developer's `.env` cannot change the result. Backend suite passes.
- **Docs:** README section "Changing or adding an NER model", `.env.example`, `THIRD_PARTY_NOTICES.md`, `project_documentation.md`, English accuracy bullet.

### 2026-11-25 21:14 - D2(a) and D4 decided; Otter allowed with remote code under a pin
- **D4 (owner, 25 Nov):** the tool will process **mixed text** (news, social media, emails and web text, documents), not mainly finance or legal text. Consequences: B-noFIN stays the English default (its fair test, English-EWT, is mixed web text; FIN at 0.19 is a documented limitation, not a blocker); the in-house test set (D3) should mix the same text types.
- **D2(a) (owner, 25 Nov, for the mentor):** the default for every language without a model of its own (fr, es, de, ru, zh, ar, ja, ...) is now `Davlan/xlm-roberta-base-ner-hrl` (AFL-3.0; registry name `multi-davlan-hrl`), replacing `Davlan/xlm-roberta-base-wikiann-ner`, which has no declared licence. This removes the release blocker. Measured earlier (strict F1, human-labelled): +0.25 to +0.32 on cased text in every language (ru 0.74, ar 0.81, ja 0.64-0.72, de 0.82, zh 0.71-0.78); weaker on lower-case text (es 0.36, de 0.44, fr 0.46, zh 0.53 on MultiCoNER). The old model stays in the registry (`multi-davlan-wikiann`) only to reproduce old numbers. Both models share the same 9-label head including DATE; a 5-sentence check (en, de, fr, es, ru, sentences with a date) showed no DATE from either model, while the old model tagged the Spanish date "14 de marzo de 2025" as LOC and hrl did not. That check is anecdotal, not a measurement.
- **Otter with `trust_remote_code` (owner, 25 Nov):** allowed, as a registered option used for NO language yet (the lower-case gain, es 0.70 / fr 0.69 against 0.36 / 0.46, is to be confirmed on the in-house set first; routing is a later one-line decision per language). Safety rules in code, because loading it runs Python from the model's repository: (1) only a registry entry can run remote code, never a model given by id or folder; (2) the entry must pin a full 40-character commit hash (`8729188e4f5fc7948d0e9dfd7d7e6d36c2e7270d`, the commit reviewed on 18 Nov), checked at startup, so a later push to the model page cannot change what runs; (3) `loader: otter` must also say `trust_remote_code: true` explicitly; (4) `NER_ALLOW_REMOTE_CODE=0` refuses every such model (a model with a `fallback` then falls back); (5) the result cache key contains the pinned commit and threshold, so changing them never reuses old results; (6) a warning with the commit is logged at every load. New `backend/otter_ner.py` wraps Otter like a normal pipeline (label mapping, offsets found again when missing, threshold 0.25 tuned on MultiCoNER train); it is a copy of the logic in `evaluation/gliner_adapter.py` (which is bundled alone for Colab).
- **Real check on this laptop (Windows, CPU):** Otter loaded at the pinned commit through `otter_ner.load` (download took a few minutes on an unstable connection; first prediction 22 s warm-up, then 0.2-0.3 s per sentence). Spanish lower-case "la reunion es el 14 de marzo en madrid con pedro sanchez de telefonica": madrid LOC, pedro sanchez PER, telefonica ORG; German: Angela Merkel PER, Siemens ORG, München LOC; Russian: Владимир Путин PER, but Москву (LOC) missed at threshold 0.25, consistent with Otter being weaker on cased Russian. Three sentences, an existence check, not an accuracy measurement.
- **Tests:** backend suite passes; new tests for the remote-code rules (unpinned / short hash / branch name / missing flag / unknown loader all refuse to start; an id-only model never gets remote code; the switch; the otter loader receives pin and threshold; cache tag), for the Otter wrapper, and for the new default; evaluation tests (26) pass.
- **Docs:** README (route table, remote-code paragraph, accuracy bullet for other languages, limitations), `.env.example`, `THIRD_PARTY_NOTICES.md` (hrl AFL-3.0 notice requirement, Otter), `project_documentation.md`.
- **Still open:** D3, D5, D6, U1 (which Hugging Face account), U2 (CoNLL-2003 terms); in-house mixed test set to decide whether Otter is routed for Spanish / French.

### 2026-11-25 22:00 - D6 step 1: ONNX builds belong to one model (registry), no more silent mismatch
- **Problem found:** `NER_ONNX_DIR` applied one ONNX export to whatever the English model was. After D1 changed the English default, an old bert-base export left in someone's `.env` would have kept answering instead of B-noFIN, with no error and no log line, and the result cache would have stored bert-base output.
- **Now:** a model's registry entry can carry `onnx_dir` and `onnx_file` (default `model.onnx` = fp32, identical output; INT8 stays opt-in because it failed the 0.01 F1 gate on BTC). The build serves every language that uses that model. `export_onnx_ner.py` writes `export_info.json` (source model, files, opset, time); the app refuses a build whose recorded source is another model. `NER_ONNX_DIR` / `NER_ONNX_FILE` still work for English only, log a deprecation warning, and cannot be checked for folders made before `export_info.json` existed. An entry in the user's own `NER_MODELS_FILE` overrides a bundled entry with the same source (last wins).
- **Never a failure:** a missing ONNX file, or one that cannot be loaded (onnxruntime not installed, damaged file), logs a warning and loads the same model the normal way. It does not use the registry `fallback` (that would be a different, less accurate model). `GET /health/models` has `ner_onnx`; the result-cache key holds the build in use (it already did for English) so fp32, INT8 and PyTorch results are never mixed.
- **No behaviour change today:** no registry entry has an ONNX build yet, and nobody's `.env` is changed. D6 itself (make ONNX the default) is still open; step 2 needs the B-noFIN weights: export, then PyTorch against ONNX fp32 on WNUT, BTC, English-EWT and FIN, gate = identical predictions or at most 0.01 F1.
- **Tests:** 15 new in `tests/test_onnx_registry.py` (build per entry in any language, fp32 default, relative path, missing file, broken build falls back to the same model, other model's export refused for registry and old setting, old setting still works with a warning, registry beats old setting, cache key, health, bad fields refuse to start, export info written, user entry overrides bundled entry).

### 2026-11-26 16:20 - B-noFIN seed chosen; D6 step 2: its ONNX fp32 build gives identical output
- **Seed:** `B_noFIN_plain_s1`, on validation F1 only (s0 0.7544, s1 0.7646, s2 0.7635; rule fixed before looking: highest, lower seed number within 0.002). The weights came from the owner's Google Drive copy (`WS2_Colab/ws2b_results`), copied to `D:/models/b-nofin-s1` for the work.
- **Export:** `export_onnx_ner.py` on the seed-1 folder, 145 s: fp32 326 MB, INT8 82 MB; `export_info.json` written (D6 step 1).
- **Accuracy (gate):** the fp32 build was run through the app's registry path (`NER_MODELS_FILE` entry with `onnx_dir`, confirmed by `_ner_onnx_used`) on the four full English test sets and compared with the Colab GPU PyTorch run of the same seed by the new `evaluation/compare_runs.py`: **0 of 5,669 sentences differ**, strict F1 identical (WNUT 0.486, BTC 0.818, FIN 0.189, EWT 0.772), largest score difference 0.0001. Gate passed.
- **Speed (laptop, busy: CPU 42%, 1.4 GB free):** ~2,000 characters p50 ONNX 651 / 699 / 811 ms against PyTorch 872 / 1,159 / 1,298 ms in three paired runs (1.3x-1.7x); ~200 characters 75 against 152 ms; bert-base-NER PyTorch in the same session 1,875 ms / 304 ms. p95 unreliable on this machine (ONNX 888-2,912 ms). ONNX uses about 0.14 GB more peak RAM. Cold start 13.1 s (ONNX), 12.3 s (PyTorch).
- **Per type on EWT (seed 1):** PER 0.862, ORG 0.604, LOC 0.818.
- **Model card:** the four "TO FILL IN" fields filled (seed 1, the rule, validation F1 0.7646, this run's scores), per-type and measured speed added; the "about twice as fast" sentence replaced by the measured ranges.
- **New tool:** `evaluation/compare_runs.py` (sentence-level comparison of two saved runs, with the D6 gate), 4 tests.
- **Not done:** INT8 for this model; a quiet-machine timing; the way the ONNX file reaches other installations (publish `onnx/model.onnx` with the weights and let the registry fetch it, or export on first start) is not built. D6 itself stays the mentor's decision; the evidence it asked for ("identical output") is now there for the new English model.

### 2026-11-26 18:15 - Option B of the CoNLL question prepared: WS2c notebook (B without CoNLL)
- **Why:** CoNLL-2003 is Reuters news text distributed for research use; if the mentor or the UPES IPR cell decide that a model trained on it cannot be published under an open licence, the English model needs a replacement. (Checked first: the public repository contains no dataset text at all, only `evaluation/data/MANIFEST.json`, so the question concerns the model weights only, not the code.)
- **What:** new run `B_noCoNLL_plain` in `training/colab_runner.py` (same student, no teacher, same hyper-parameters as `B_noFIN_plain`, sources `wnut2017,btc` = 8,608 training sentences, both CC-BY-4.0), started only when named (`LATER` tags, so the WS2 notebook never runs it). `training/make_ws2c_bundle.py --out <folder>` writes `WS2c_noCoNLL_Colab.ipynb` + `ws2c_bundle.zip` (1.7 MB) without touching the WS2/WS2b packages that were actually run; it trains seeds 0, 1, 2 on the same 1,997 WNUT + BTC validation sentences and scores them on WNUT, BTC, FIN, English-EWT and the CoNLL **test** set (to measure the loss on news text).
- **Clean-room check:** bundle unpacked in an empty folder; 8,608 / 1,997 sentences; dry run prints three seeded commands with `--sources wnut2017,btc --alpha 1.0`; a 64-sentence CPU smoke training produced a `best` folder; all five test sets load and score from the bundle.
- **Reference for the comparison:** today's model (B_noFIN seed 1, through its ONNX fp32 build, identical output) on the full CoNLL-2003 test set: strict F1 0.922 [0.914, 0.930] (3,453 sentences). In-domain for it (trained on CoNLL train), so a model without CoNLL will be lower there; the question is by how much, and what happens on English-EWT (the fair test, 0.772 for seed 1).
- **Tests:** 4 new in `training/tests/test_ws2c.py`; training tests 11 pass.
- **Bug found and fixed while building:** the bundle builder's default output folder is "next to the repository", which since the move to `D:/repos` is `D:/repos/WS2_Colab`, not the project folder; the new script takes `--out` (the stray files were removed). The old `make_colab_bundle.py` has the same default; not changed, because it must not be re-run.
- **Waiting for:** the owner to run the notebook on Colab and put `ws2c_runs` in `C:/Users/muska/major project/ws2c_runs`.

### 2026-11-26 18:40 - WS2c results: the English model without CoNLL (licence backup)
- **Run:** owner ran `WS2c_noCoNLL_Colab.ipynb` (18:30); `ws2c_runs.zip` (15 files: 3 seeds x WNUT, BTC, FIN, English-EWT, CoNLL test) extracted to `C:/Users/muska/major project/ws2c_runs` and copied to `evaluation/runs`. Analysis with the existing `bootstrap.py` and `seen_unseen.names_only_counts`, same as WS2b.
- **Result (details in RESULTS.md, "WS2c"):** WNUT, BTC and FIN unchanged (all paired intervals include 0). English-EWT 0.746 +- 0.031 against 0.762 +- 0.009: seeds 1 and 2 equal today's model (-0.011, +0.006, intervals include 0) and beat bert-base by +0.06; seed 0 is 0.711, -0.044 [-0.063, -0.023] against today's model and no better than bert-base. CoNLL test (news) 0.761 +- 0.022 against 0.922 for today's model (in-domain for it).
- **Reading:** removing CoNLL keeps social-media quality and, for two of three runs, mixed-text quality, but makes the recipe three times less stable between runs and costs clearly on news text. The WNUT + BTC validation set does not detect the weak run (seed 0 looks normal there), so a run could only be chosen safely with a held-out mixed-text check (D3) or more seeds.
- **Decision support:** if the mentor / IPR cell accept CoNLL (option A), today's model stays; option B is a usable fallback, not an improvement. Not yet available: the WS2c seeds' validation scores (`training_log.json` in Drive `ws2c_results`).

### 2026-11-26 19:05 - Deployment readiness: frontend on Vercel, backend on Railway
- **Decision (owner):** frontend on Vercel, backend on Railway (instead of Hugging Face Spaces). Teammates are pushing a Dockerfile; this change does not touch it.
- **Blockers found in the code and fixed:** (1) the database address: Railway gives `DATABASE_URL`, the app read only `POSTGRES_URL`; `database_url()` now takes either and rewrites the old `postgres://` scheme that SQLAlchemy 2 refuses. (2) CORS allowed an exact list only, but every Vercel preview deployment has its own address; `CORS_ORIGIN_REGEX` (default off) allows a narrow pattern; a test checks the documented pattern accepts the project's addresses and refuses look-alikes. (3) The frontend had no production build: `npm run build:web` (`expo export --platform web`) and `frontend/vercel.json` (build command, `dist`, single-page rewrite, as in Expo's Vercel guide). Checked: the build finishes in about 2 minutes and the API address given at build time is inside the JavaScript bundle, with no localhost fallback left.
- **Found while checking the providers' documentation (to re-check before deploying):** Railway's config-as-code files (`railway.toml` / `railway.json`) are deprecated and stop working on 2026-12-01, so no such file is added and the settings are documented for the dashboard; the free plan's 0.5 GB per service is far below what the models need (about 3-5 GB estimated: about 1 GB per NER model, several hundred MB per translation model); Hobby bills memory by use and gives a 5 GB volume.
- **For the Dockerfile review:** CPU-only PyTorch wheel, `0.0.0.0:$PORT`, one worker, volume at `/data` for `HF_HOME`, `DOC_DIR` and `RESULT_CACHE_PATH`; the server answers only after `PRELOAD_MODELS` has loaded, so preload `none` on the first deploy or raise `RAILWAY_HEALTHCHECK_TIMEOUT_SEC`.
- **Tests:** 7 new in `backend/tests/test_deploy_settings.py`. README section "Deploying", `.env.example`.

### 2026-11-26 19:45 - Hosting changed to free: backend on an Oracle Always Free VM, frontend on Vercel
- **Why the change:** Railway's free plan gives 0.5 GB per service (the backend needs about 3-5 GB) and its Hobby plan bills memory by use; the owner cannot pay. Checked other free offers on 2026-11-26: Render and Koyeb free about 0.5 GB; Hugging Face Docker Spaces now require a paid plan (HF docs: creating a Docker Space on cpu-basic without a subscription fails with HTTP 402; only static and 2 ZeroGPU Gradio Spaces are free); UPES will not provide a server. Oracle's official Always Free page: Ampere A1 1,500 OCPU-hours and 9,000 GB-hours per month = 2 OCPUs and 12 GB, 200 GB block storage, home region only, for the life of the account; an instance may be reclaimed if over 7 days CPU (p95), network and memory (A1 only) are all below 20%. (Several 2026 guides still say 24 GB; the official page says 12 GB.)
- **Added `deploy/oracle/`:** `docker-compose.yml` (backend built from the team's Dockerfile, PostgreSQL 16, MongoDB 7 with its cache capped at 0.5 GB because by default it takes about half the machine's memory, Caddy 2 for automatic HTTPS; only ports 80/443 are public; models, documents and the result cache on a volume), `Caddyfile` (60 MB uploads, 10-minute proxy timeout for long documents), `.env.example` (preloads two models, which also keeps memory above Oracle's 20% idle threshold), `setup.sh` (Docker, opens 80/443 in the VM's own iptables, which Oracle's Ubuntu images block even when the console allows them, 4 GB swap, clone, `.env`), `README.md` (console steps).
- **Checked:** `docker compose config` accepts the file (with a temporary `.env`, removed after); `bash -n setup.sh`; `.env` is git-ignored and `.env.example` is not. **Not checked:** a real Oracle VM (no account yet), the Caddyfile with Caddy itself (Docker Desktop was not running), the team's Dockerfile (not pushed yet).
- **README:** the deploy section now describes Oracle + Vercel; the Railway-specific text written earlier today is replaced (the `DATABASE_URL` / `CORS_ORIGIN_REGEX` support stays, it is useful on any host).

### 2026-11-26 20:00 - Review of the team's Docker files (Astha Gupta, pushed to main 19:14)
- **Backend `Dockerfile`:** meets the deployment needs: CPU-only PyTorch wheel installed first, `uvicorn` on `0.0.0.0:8000`, one worker (the default), tests/evaluation/training and `.env` excluded by `.dockerignore`. `python:3.11-slim` has an arm64 image, so it builds on Oracle's Arm VM. `deploy/oracle/docker-compose.yml` builds from it and overrides `HF_HOME` to the volume.
- **Root `docker-compose.yml`** (local all-in-one stack, also frontend via nginx): fine on a laptop, unsafe on a server: it publishes PostgreSQL and MongoDB (no authentication) on all interfaces and carries a 45-character default `JWT_SECRET`. The app accepted that default because it only refused known placeholders and secrets under 32 characters; since the repository is public, anyone could have signed valid login tokens on a server started without `JWT_SECRET`. **Fixed:** the default is now in `_UNSAFE_SECRETS` (replaced by a random per-process secret with a warning), and a test reads every `JWT_SECRET` default in `docker-compose.yml` and requires it to be refused. `deploy/oracle/README.md` warns not to use the root compose file on the VM.
- Their CI run on main passed; the training-export feature (CoNLL/BIO, JSONL) and the frontend Dockerfile/nginx are outside the deployment path chosen (frontend on Vercel) and were not reviewed in depth.

### 2026-11-27 15:00 - "Translation does not work" (teammate report): checked live; two fixes
- **Check (main 55a30a3, local uvicorn with throw-away SQLite and Mongo database, dropped afterwards):** `evaluation/e2e_live.py` 38/38 with Azure (9 Indian languages + Hinglish to English, NER, save/list/export, document job). Seven directions (en->hi/fr/de/ja/ta, hi->en, auto->fr): 7/7 with Azure (0.1-0.7 s) and 7/7 with the offline models only (`TRANSLATION_PROVIDERS=local`): the first request for a language that is not cached downloads its model, en->fr 83 s and en->de 96 s on this connection; cached languages 6-20 s. The frontend's `/api/translate` request matches the backend's model. So the code works; likely causes of the report: the Vercel site has no backend yet, or the Docker setup (below).
- **Fix 1, Docker had no Azure:** the root `docker-compose.yml` passed no Azure settings and `backend/.dockerignore` keeps `backend/.env` out of the image (correct), so in Docker only the offline models translated, with minute-long first requests. The backend service now takes `AZURE_TRANSLATOR_KEY`, `AZURE_TRANSLATOR_REGION`, `AZURE_TRANSLATOR_ENDPOINT` and `HF_TOKEN` from a `.env` file next to the compose file (git-ignored; new root `.env.example`). `backend/.env` is deliberately not mounted: it holds Windows paths (e.g. `HF_HOME=D:/huggingface`, possibly `NER_MODELS_FILE`) that would break the Linux container. Checked with `docker compose config`: with a test `.env` the key reaches the backend, without it the values are empty and the app skips Azure (`is_configured()` is false for an empty key).
- **Fix 2, a slow first request looked like a freeze:** "Analyze & Translate" now shows the current step on the button (Detecting language / Finding entities / Translating / Saving) and, when a step takes more than 8 s, a note under the button that the server is loading that language's model for the first time (1-2 minutes; later requests take seconds). The note stays until the step ends (a toast disappears after 3 s). `tsc --noEmit` passes.
- **README:** Docker quick-start paragraph (Azure via `.env`, first-use downloads, at least 6 GB for Docker Desktop, laptop only).

### 2026-11-27 15:45 - Correction: the documented CORS pattern was not "narrow"
- **What was wrong:** the deploy docs (26 Nov) called `^https://annotation-tool(-[a-z0-9-]+)?\.vercel\.app$` a narrow pattern and a test claimed it allowed "nothing else". Any Vercel user can create a project named `annotation-tool-<anything>`, whose address matches. Impact is limited (logins use a Bearer token, not cookies, so another site cannot act as a logged-in user), but the claim was wrong.
- **Now:** docs (`main.py`, both `.env.example` files, README, `deploy/oracle/README.md`) recommend the exact production address in `CORS_ORIGINS`, which is `https://annotation-tool-chi-eight.vercel.app` (found 27 Nov; public since the team turned off Vercel Authentication), and the regex only if preview deployments must reach the backend, with a team-scoped example `^https://annotation-tool-[a-z0-9-]+-annotation-tool1\.vercel\.app$` and the statement that no `vercel.app` pattern is airtight. The test now checks the team's real preview addresses match, other teams' and look-alike addresses do not, and asserts the known limit (a project named to fit still matches).
- **Also found:** the production bundle has no `EXPO_PUBLIC_API_URL`, so the site calls `https://annotation-tool-chi-eight.vercel.app:8000` (fallback in `config.ts`); every API call fails until the backend is hosted and the variable is set and redeployed.

### 2026-12-01 16:21 - Fixes after reviewing the admin, rental and NER-only/translate-only changes (main 48bb46a)
- **Scope:** review of the 10 commits pushed directly to `main` after PR #14. Each defect below was reproduced on a separate copy (SQLite, stand-in models) before it was fixed. The rental rules (quota counting, expiry, renewal, revocation) are unchanged: they need a product decision.
- **Admin takeover:** `seed_admin_from_env()` promoted any existing account named `ADMIN_USERNAME` and kept its password, so on a server with open registration whoever took the name first became admin. An existing non-admin account is now promoted only if `ADMIN_PASSWORD` verifies against its stored hash; otherwise an error is logged and nothing changes. Accounts that are already admin are not checked, so an admin promoted wrongly by the earlier version must be found and demoted by hand.
- **Tokens outlived their account:** a JWT identified only the username, so a deleted user's unexpired token opened a new account registered under that name. Tokens now carry `acc`, a keyed HMAC-SHA256 (128 bits kept) of the account's salted password hash, compared in constant time. A numeric id would not be enough, because SQLite can reuse it. Password changes now also end earlier sessions. Tokens issued before this change are refused, so every user logs in once more.
- **Language detection:** commit 2071bfb mapped every language outside the offline translator's list to `en`, which sent Italian, Portuguese, Dutch and Korean text to the English NER model and gave translation the wrong source. The fallback does have a use: on the UNER EWT English test set (2,077 sentences, tokens joined by spaces, langdetect seed 0, langdetect alone) an unsupported language was predicted for 41.3% of sentences with 1-2 words, 31.5% (3-4), 12.5% (5-7), 6.7% (8-11) and 0.5% (12 or more). It now applies only to text with fewer than 8 words whose letters are all ASCII. Limits: the threshold was chosen on that English test set, so it is not an independent estimate; its cost on short Italian, Portuguese or Dutch text was not measured (such text still becomes English; choosing the language by hand avoids it); English text of 8 or more words can still be misdetected.
- **Job mode lost on restart:** `mode` was not persisted, so an interrupted NER-only job resumed as `both` and could send the document to the translation provider. `jobs.mode` is now stored (added at startup to older tables; jobs without a value run as `both`, as before).
- **Approval crash:** approving a rental request for more than 3650 days is now a 400 (99,999,999 days gave a 500), the limit the other rental endpoints already use.
- **Memory:** the defaults `NER_MAX_MODELS` (4) and `LOCAL_MT_MAX_LOADED` (6) are 2 again, the documented values.
- **Tests:** 28 new ones (`backend/tests/test_admin_seed_tokens_and_modes.py`), including that all admin routes answer 403 to normal users and 401 without a login. On 48bb46a 20 of the 28 fail; the other 8 cover behaviour that was already correct. The column migration was tested on SQLite only, not on PostgreSQL.
- **Open:** since 2071bfb offline translation caps its output at min(400, max(64, 2.5 x input tokens)) instead of 400. Translation quality has not been measured again, so the offline translation results in `evaluation/RESULTS.md` describe the earlier setting.

### 2026-12-01 22:26 - Offline translation output limit checked; nukta bug found in four more languages (not fixed yet)
- **Question:** does the output cap min(400, max(64, 2.5 x input tokens)) from commit 2071bfb reduce offline translation quality compared with the earlier fixed 400?
- **Method:** `evaluation/check_mt_output_cap.py` (new): paired, 40 WMT24++ segments per direction (seed 0), beam 2, main 3308b89, result cache off. It counts generation steps per batch and translates a segment again with 400 only if a batch reached the cap. 16 directions from English (640 segments) and 9 Indian languages into English (360). The assumption that the other segments are unchanged was checked with both limits on all 80 French and Hindi segments from English: 80 of 80 identical.
- **Result:** from English, 0 of 640 segments reached the cap (closest: Russian 86%, Japanese 81%), and chrF++ is within 0.2 of the latest earlier values in all 16 languages. Into English, 2 of 360 reached it, both Bengali repetition loops caused by the bug below and unusable with either limit. No evidence in this sample that the cap harms normal translations. This closes the translation re-measurement left open in the previous entry, within the limits listed in `evaluation/RESULTS.md`.
- **Bug found:** the M5 nukta fix covers only Devanagari. The Bengali, Gurmukhi, Oriya and Gujarati normalisers of `indic-nlp-library-itt` 0.1.1 have the same wrong constant. All 11 precomposed nukta letters in Bengali script (3, also used by Assamese), Gurmukhi (6) and Odia (2) reach the model as literal escape text. Translations containing it: Bengali to English 30 of 40, Punjabi to English 8 of 40, the other 23 directions 0 of 920. The M5 evaluation missed it because it measured only English to X; its one-sentence round trip per language did not reveal it. The normaliser's colon and addak rules were also checked: no damage.
- **Open:** fix the constants, add a test for every affected letter, measure Bengali and Punjabi into English again. The Bengali and Punjabi into-English scores must not be quoted until then. Speeds are not reported, because the laptop slept during some runs (Windows event log).

### 2026-12-01 22:34 - Nukta bug fixed for Bengali, Assamese, Punjabi and Odia
- **Fix:** `backend/indic_processor.py` sets the correct one-character nukta on all five affected normaliser classes (Devanagari, Bengali, Gurmukhi, Gujarati, Oriya). The text replacement that handled only the Devanagari escape is no longer needed and was removed.
- **Cache:** translation keys do not depend on this code, so damaged translations would have been returned after the fix. `result_cache.SCHEMA_VERSION` is now 3, so all older entries are ignored (NER and Azure results too). They are computed again when needed, which uses some Azure quota once.
- **Tests:** 27 new ones: every precomposed nukta letter as a code point (11 Devanagari, 3 Bengali, 3 Assamese, 6 Gurmukhi, 2 Odia) must give the same model input as letter plus nukta; every normaliser class with a NUKTA must hold its own one-character sign; and translations cached under version 2 are not reused. On 3308b89, 16 of the 27 fail; the 11 that pass are the Devanagari letters fixed in M5.
- **Measured again (40 segments each, same sample):** Bengali to English: escape text 30 -> 0 outputs, chrF++ 47.9 -> 54.0, BLEU 19.8 -> 28.9, segments reaching the output cap 2 -> 0. Punjabi to English: escape text 8 -> 0, chrF++ 61.3 -> 62.0 (within noise), BLEU 36.4 -> 38.0. Assamese and Odia quality was not measured (no WMT24++ data).
- **No side effects found:** for the other 7 Indian languages into English (280 segments), old and new code give identical model inputs with PYTHONHASHSEED 0, 1 and 2.
- **Found, not fixed:** placeholder numbering (`<ID1>`, ...) in `_wrap_placeholders` iterates over a `set`, so it changes between processes and offline translation of text with placeholders is not fully reproducible. This was there before the fix: the old code also differs between two runs. The effect on quality was not measured.

### 2026-12-01 22:45 - Documents brought up to date: RESULTS main table, project report v1.8, plain-language guide v1.5
- **RESULTS.md main table:** offline Chinese 17.8 -> 16.4 and Arabic 32.1 -> 30.4 (chrF++). These have been the values since WS1 (target-language token, 2026-11-16; changes within noise) and were confirmed on 2026-12-01, but the main table still showed the older ones. The gaps to Azure (October values, not run again) become 15.6 and 8.2. No new measurement.
- **Project report v1.8:** covers 25 Nov to 1 Dec. Statements that had become outdated were replaced (the default models, the review screen, the number of tests, and others). Decisions D11 (CoNLL-2003 licence, open), D12 (rental rules, open) and D13 (hosting, decided, backend not hosted) were added. The corrections register now includes the incomplete nukta fix of 23 Nov and the outdated Chinese and Arabic scores.
- **Plain-language guide v1.5:** chapter 6, section 9 corrected; sections 12-15 added.
- **Not confirmed in the records:** that the B-noFIN weights have been uploaded. The report says so.

### 2026-12-01 23:01 - Exactly one admin, named by ADMIN_USERNAME
- **Before:** `ADMIN_USERNAME` only created or promoted an account at startup. An admin could create more admins (`POST /api/admin/users`) or promote anyone (`PATCH /api/admin/users/{id}`), and the stored role alone gave admin rights.
- **Now:** every admin check needs both the stored role and the `ADMIN_USERNAME` name (case ignored; read on every request). With an empty setting nobody is admin. The API refuses to create or promote another admin, and the role buttons are gone from the admin screen. The role sent to the frontend follows the same rule.
- **Startup:** once the configured admin is in place, all other admins become normal users (their accounts and data stay). If the admin is refused or cannot be created, no stored role changes, so correcting a wrong setting is enough to restore the earlier admin. If old data has names that differ only in case, the exact spelling wins.
- **Reserved:** nobody else can register, or be given at account creation, the admin's username or email, even before the admin exists. The message is the usual "already registered", so registration does not say that the name belongs to the admin.
- **Also fixed:** a failed admin setup logged the whole database error, which can contain the password hash. Now only the error type is logged, and an email that is already in use gets its own message.
- **Limit:** an account that has the `ADMIN_USERNAME` name and already has the admin role is trusted without a password check, because its password may have been changed in the panel. If the version before PR #15 promoted the wrong person, that account must be checked by hand. A new database does not have this problem.
- **Tests:** 19 new ones (`backend/tests/test_single_admin.py`). On c8df812, 15 of them fail; the other 4 cover rules that already worked.

### 2026-12-02 00:06 - Step 1 of the admin changes: access policies, rental rules, activity log
- **Why:** rented IDs should follow least privilege. Registration was open and new accounts had no limits, so anyone could avoid a rental by making another account.
- **Access policies** (`backend/access_policy.py`, pure functions): none, viewer, NER only, translate only, annotator. Upload and export are extra permissions that are off by default; unknown policies or extras give nothing. New accounts start with none. `require_permission()` guards the user routes; `get_current_user` alone is used only for an account's own status, rental requests and stopping its own job. A test calls every API route as an account that is waiting, so a new route without a permission fails the test. Permissions planned for later steps (shared items, tasks, downloads) cannot be given as extras yet. Viewer and Annotator already list one each; no code uses them yet.
- **Upgrade:** `users.access_policy` has no database default. When the column is added, existing accounts get annotator + upload + export in the same transaction. An account that is missed, or created later, has no access. IDs revoked by older versions are stored as normal accounts and cannot be told apart, so they keep access until reviewed.
- **Rental usage:** taken before the work by one conditional UPDATE (no check-then-write race) and given back on failure. NER and translation count 1 analysis each; a document job counts 1 for each part that succeeds. Characters count the same way, so using both features on a text counts its characters twice (before, once). The charge is stored with the job, so a restart does not count it twice and a lost job gives it back. If the server stops between giving usage back and saving the job, the retry of that job may not be counted. Saving a result no longer costs usage, but a rented ID can save at most one new entry per analysis.
- **Rental states:** expired = status and renewal request; suspended or revoked = status only. Before, revoking turned the ID into a normal account without limits. A revoked ID now stays a rented ID and needs a new rental. An active rental without a readable end date counts as expired. New or renewed rentals need a policy, and an analysis limit if the policy allows NER or translation; older rentals without a limit keep working until they are renewed.
- **Document jobs:** permissions are checked again when a job starts or restarts, and the admin removing access stops that account's running jobs. If a rental ends during a job, the job may finish.
- **Activity log:** action, actor, languages, sizes and ids, never text, results or file names (tested with a marker word). Two server log lines no longer contain file names. Deleting an account keeps its rows but removes their user id, so a later account with a reused id cannot get them. There is no page or automatic deletion of old rows yet (Step 2). Admin list previews are limited to 200 characters; registration and My Access say what the admin can see.
- **Frontend:** menus and buttons follow the permissions sent by the server, one policy picker is used in all admin windows, and a refused request (403) reloads the account. Accounts without the edit permission save a repeated analysis as a new entry, because updating the saved one is not allowed for them.
- **Bug found:** saving an edit in the Review screen always failed with a server error (since 2071bfb): `patch_annotation` read two fields that the request model did not have. Fixed and tested.
- **Live check:** `evaluation/e2e_live.py` now needs the admin's login (environment variables only, https unless local), approves its test user and deletes it at the end.
- **Tests:** all backend tests pass on SQLite. The access, admin, job-persistence and API tests (172) also pass on a temporary PostgreSQL 18 server, including 12 simultaneous requests against a limit of 3. The upgrade from 87d5939 was checked there with a normal and a rented account. A run of the web build in headless Edge (temporary SQLite, fake NER and MongoDB) passed 22 of 22 checks, from registration and approval to revoking an ID while its page was open. Not tested: real models, real MongoDB, Oracle.

### 2026-12-02 01:50 - Step 2 of the admin changes: user details, account control, groups
- **User details:** last login, groups, usage and activity per account, with date, action and success/failure filters and pages. The admin chooses whole Indian days (UTC+05:30, at most 366), and the server converts them to UTC. The log's UTC timestamps have a fixed format, so they can be compared as text. Usage counts successful work only; failures are counted separately. The admin's own page also lists actions on other accounts, but not their usage.
- **Full text:** `GET /api/admin/annotations/{id}` is read-only. It writes its log row before returning the text and answers 503 without the text if the row cannot be saved. The row stores the admin, the owner, the annotation id and the time, never the text.
- **Log clean-up:** user activity is deleted after 180 days and admin actions after 365, at startup and once a day. `users.last_login_at` keeps the last login; for older accounts it is taken from the log until their next login.
- **Force logout:** login tokens contain `users.session_version`, which is increased by one UPDATE. Tokens without it count as version 0, so the update itself logs nobody out.
- **Disable and delete:** Disable can have a reason, stored with the account. It is shown only to the admin and not logged. It is cleared when the account is enabled or rented again. Delete needs `confirm_username` to match exactly, which the server checks. The quick Delete button is gone from the user list.
- **Groups:** tables `user_groups` and `group_members`. Names are unique whatever their upper or lower case. Adding members is all-or-nothing, the admin cannot be a member, and an account that becomes the admin leaves its groups. `access_policy.py` does not use groups, and a test checks that membership does not change what a user may do. Group changes are logged with the group name.
- **Log accuracy:** if a document's entities succeed but its translation fails, the log now records entities only. Before, it recorded both.
- **Found by browser tests:** (1) on phones, the header made the browser zoom the page out, and Admin Panel and Logout were off the screen. This was there before Step 2. Below 768 px the menu now has its own line. My first phone check passed wrongly, because it used the zoomed-out width reported by the browser. The corrected check uses the real 390 px, and all seven of its admin layout checks failed on the old header. (2) An admin message could disappear early, because an older message's timer hid it. (3) A long username made the My Access page too wide. All three are fixed.
- **Tests:** 32 new backend tests. On a temporary PostgreSQL 18 server, 130 account, access, admin and job-persistence tests pass, and a Step 1 database (184c732) was upgraded with a working old login, also after a second start. In headless Edge, 45 of 45 Step 2 checks (including 390 px width and a 30-character username) and 22 of 22 Step 1 checks pass, with temporary SQLite and fake NER and MongoDB. Not tested: real models, real MongoDB, Oracle and real phones.
- **Not in this step:** sending files, annotations or tasks to users. Groups cannot be used for sending yet.

### 2026-12-02 14:21 - Step 3 of the admin changes: file library and sharing
- **Why:** the admin wants to share files with one user, chosen users, a group or everyone, and control what each person may do with them.
- **Two layers:** a user gets a file only when the account may see shared files AND a share for that user is active. Viewer includes `shared.view`; for the other policies it is an extra, and `files.download` is an extra that needs it. Both are off by default and existing accounts do not get them (`access_policy.extra_allowed`). Groups still give no permission: the send preview lists who will not get the file and why.
- **Tables:** `shared_files` (the file name is stored only here, never in the log), `file_shares` (analyse/download switches, last day, ended) and `file_share_recipients` (one row per person, with where it came from: direct, `all` or `group:<id>`). `jobs.shared_file_id` is added by the migration.
- **Sending:** `/share/preview` returns the recipients and a fingerprint; `/share` sends only if the list is still the same, otherwise 409 and a new preview. Only the people listed get it; users who register or join a group later do not. Each recipient gets one log row. A share can end on a chosen day (Indian time, at most 10 years away).
- **Ending access:** the admin can end one share, remove one person (all their shares of that file) or delete the file. Leaving a group or deleting it removes only what came through that group and stops running jobs on those files. Deleting an account removes its rows.
- **Using a file:** text is shown in pages of 5,000 characters. Downloads are always saved as attachments (`application/octet-stream`, `nosniff`, `no-store`). Analysing copies the text into the user's own document job, and the result stays in their History after access ends (agreed). Files with no readable text can only be downloaded. Limits: 50 MB per file and `SHARED_FILES_MAX_GB` in total (default 5), checked under a lock.
- **Storage:** `FILE_DIR` (default `backend/shared_files`; `/data/files` on a volume in Docker and on Oracle). It is ignored by git and Docker, and must be backed up with the database. At startup unfinished uploads older than an hour are removed; files without a database row are only reported.
- **Frontend:** Admin Panel > Files (upload, details, send form with preview, shares, who can use it now), a shared picker for users, groups and all users, and *Shared with me* for users (view, analyse, download, only as allowed). The policy picker offers only the extras that fit the policy. Placeholders in the new admin screens were as dark as typed text and are now light.
- **Tests:** 35 new backend tests. The whole suite (520) passes on SQLite and on a temporary PostgreSQL 18 server, except 2 that need the real models and are skipped. A Step 2 database (6a04231) was upgraded on PostgreSQL: the old login works and gets no new permission, and upload, preview, send, view, refused download, leaving the group (the direct share stays), removing access and deleting the file (nothing left on disk) all work. In headless Edge, with temporary SQLite and fake NER and MongoDB, 23 of 23 Step 3 checks (including 390 px width) passed 6 runs in a row, and 45 of 45 Step 2 checks pass. The browser check had failed now and then because it clicked before a list had loaded; it now waits for each button.
- **Not in this step:** tasks and sharing annotations (Steps 4 and 5). Not tested: real models, real MongoDB, Oracle and real phones.

### 2026-12-02 15:43 - Step 4 of the admin changes: tasks
- **Why:** the admin wants to give users work on a text and check it. Agreed rules: `tasks.work` is in Annotator and an extra (off by default) for NER only and Translate only, never for Viewer; a task gives its text but never the file; leaving a group does not take a task away; late work is accepted and marked late; returned work comes back with a comment and approved work is final; analyses count as rental usage.
- **Permission:** `tasks.work` is now a real permission and an extra (`access_policy.extra_allowed`); `PLANNED` is empty. A user needs `tasks.work`, `annotations.save` and the features of the task's kind; this is checked on every request and again when an analysis starts or restarts.
- **Tables:** `tasks` (title, instructions, kind, languages, a copy of the text of at most 100,000 characters with one kind of line end, last day, cancelled) and `task_assignments` (one row per user and task, unique: status, draft entities and translation, a version number, late, the admin's comment, times). `jobs.task_assignment_id` is added by the migration.
- **Giving tasks:** the same preview and fingerprint as files (`_collect_recipients` is now shared with `_plan_share`, and `_last_day_utc` with the share's last day). The preview says why someone cannot get it (no permission, a missing feature, waiting, expired, already has it); the admin never gets tasks. A race with another window gives 409.
- **Doing the work:** *Run* writes the task text exactly (`newline=""`) and starts the normal document job; when it finishes the result becomes the draft (unless the work was submitted or removed meanwhile) and is also saved in the History. Saving and submitting are conditional UPDATEs on the version, so an older window or a finished analysis cannot be overwritten. Entities are checked against the text; an entity without a place goes to the first place of its word that is not marked yet (entities with a place are placed first). Submitting needs a result, and is refused while an analysis runs.
- **The admin:** list with counts, details with each user's progress, opening the work (logged first: no log row, no work), approve or send back (a comment is needed), remove a user, cancel (users no longer see it and running analyses stop), delete, and a CSV of the progress without text (cells that would start a formula get a `'`).
- **Log:** `admin.task_create/update/cancel/delete/assign/unassign/open/approve/return/export` and `task.view/run/save/submit`, never the text.
- **Frontend:** Admin Panel > Tasks, and *My Tasks* for users (text in pages, Run, remove and add entities, edit the translation, Save, Submit, the admin's comment). The admin no longer sees *My Tasks* or *Shared with me*: both pages were always empty for the admin.
- **Tests:** 17 new backend tests. The whole suite (537) passes on SQLite and on a temporary PostgreSQL 18 server, except 2 that need the real models. A Step 3 database (f72b8d8) was upgraded on PostgreSQL and started twice: the old login works, Annotator gets tasks and NER only does not, the Step 3 share still works, and making, giving, saving (an old version refused), submitting, approving, the CSV and deleting all work. In headless Edge (temporary SQLite, fake NER and MongoDB) 25 of 25 Step 4 checks pass, from making a task to sending it back and approving it, at desktop and 390 px width; the Step 2 (45) and Step 3 (23) checks still pass on the same build.
- **Not in this step:** sharing annotations (Step 5). Not tested: real models, real MongoDB, Oracle and real phones.

### 2026-12-02 16:43 - Step 5 of the admin changes: sharing annotations
- **Why:** the admin wants to show good work to users as an example. Agreed rules: only the admin shares; a copy is shared, not the original; the author's name is hidden unless the admin shows it; no new permission (`shared.view` is now named "See items shared by the admin"); copying into one's History is a per-share option, off by default; authors see how many people see their work, never who.
- **Tables:** `shared_annotations` (the copy: text, translation, entities as JSON, languages, title, note, whether the author is shown, the author's id and where it came from), `annotation_shares` and `annotation_share_recipients` (the same model as files: one row per way someone got it), `annotation_copies` (one copy into the History per user and item). New tables only; nothing in the existing ones changes.
- **Making a copy:** from saved work (text and translation from SQL, entities from MongoDB) or from approved task work (the task text and the user's corrected draft). It is logged on the author's account before anything is written; my first version wrote the row and then logged, which on SQLite waited 30 seconds for its own lock and then refused every time. The backend tests on SQLite caught it; on PostgreSQL it would not have shown.
- **Sending and ending:** `_collect_recipients` and `_last_day_utc` from Steps 3-4, a fingerprint, 409 when the list changed; end a share, remove a person, delete the copy. Leaving or deleting a group ends only what came through it. Deleting the author's account deletes their shared copies with every share (Step 2 promised that deleting an account deletes its work). Copies users made into their History stay.
- **Reading:** text and translation in pages of 5,000 characters and entities in pages of 50; opening is logged once (not per page). Copying needs `annotations.save` and a share that allows it, happens once, and uses no rental usage (it is not an analysis).
- **Frontend:** *Share as example* in All Outputs and on approved task work, Admin Panel > Shared work (title, note, show the author, send with preview, who can see it, shares, delete), a *Shared work* part in *Shared with me*, and a note in *My Access* for authors.
- **Tests:** 11 new backend tests. The whole suite (548) passes on SQLite and on a temporary PostgreSQL 18 server, except 2 that need the real models. A Step 4 database (72d6900) was upgraded on PostgreSQL: the old login and the Step 4 task stay, and making a copy, sending it, reading it, copying it once (the second time 409), the author's count and deleting the author (no rows left) all work. In headless Edge (temporary SQLite, fake NER and MongoDB) 15 of 15 Step 5 checks pass three runs in a row, at desktop and 390 px width, and the Step 2 (45), Step 3 (23) and Step 4 (25) checks still pass on the same build.
- **Not tested:** real models, real MongoDB, Oracle and real phones.

### 2026-12-02 17:11 - The server did not start with SQLAlchemy 2.1 (database driver)
- **What happened:** on the AWS server the backend stopped at start with `No module named 'psycopg'`. `requirements.txt` asks for `sqlalchemy>=2.0` and installs only `psycopg2-binary`. A new install got SQLAlchemy 2.1, which uses psycopg (version 3) for a URL like `postgresql://...`; 2.0 used psycopg2. The server was kept running by writing `postgresql+psycopg2://` in its own compose file.
- **Fix:** `database_url()` gives a PostgreSQL URL without a driver (`postgresql://` and the old `postgres://`) the installed driver: `postgresql+psycopg2://`. A URL that names a driver is kept. So the compose files, `.env` and hosts that hand out `DATABASE_URL` all work with SQLAlchemy 2.0 and 2.1. SQLAlchemy is not pinned: the server runs on 2.1 with the explicit driver.
- **Checked:** in a separate environment with SQLAlchemy 2.1.9 the old URL fails with the same error and the new one picks psycopg2. On the laptop (2.0.48) the deploy tests (two new) and the whole suite pass; against a temporary PostgreSQL 18 server a plain `postgresql://` URL connects through psycopg2, and the job and admin tests pass.
- **After merging:** the server's own change to its compose file is no longer needed (it can stay; it names the same driver).

### 2026-12-02 18:05 - The model for the other languages did not load on the server (protobuf)
- **Found:** on 2 Dec the live server's `/health/models` showed the `ner_multi` preload failing with "requires the protobuf library". So entity recognition for languages without their own model (fr, es, de, zh, ar, ja, ru: `multi-davlan-hrl`) did not work on the server. The Docker image installs only `requirements.txt`, which did not list protobuf; the laptop has protobuf 5.29.6 installed for other reasons, so local runs and tests never showed it.
- **Checked on the laptop with protobuf blocked from import (cached models, no download):** `Davlan/xlm-roberta-base-ner-hrl` fails to build its tokenizer exactly as on the server and works with protobuf; `dslim/bert-base-NER` works either way; `indicbert-hi` works either way through the app's existing `tokenizer.json` path (its config names a transformers 5 class, handled since earlier).
- **Fix:** `protobuf>=4.25,<6` in `backend/requirements.txt` (the laptop's 5.29.6 is inside the range); a test checks that protobuf, sentencepiece and psycopg2-binary are listed (it fails without the change). The server needs a rebuilt image after this is merged.
- **Also seen on the server, not a code problem:** English runs on the fallback `dslim/bert-base-NER`, because the B-noFIN weights are not reachable (their Hugging Face page answers 401) and no local copy is configured there.

### 2026-12-02 18:36 - Server updated to main; the multilingual model still failed (sentencepiece 0.2.3)
- **Server update (35b613d, PRs #20 and #21):** PostgreSQL and MongoDB backed up first on the server; the hand change to the compose file kept in `git stash`; pull, image rebuilt, backend restarted. All 17 tables exist (Steps 1-5), the new columns were added at start, health 200, the new routes answer 401 without a login. Vercel deployed the same commit.
- **Still failing:** the `ner_multi` preload now stops with "incompatible Protobuf Gencode/Runtime versions ... gencode 7.36.1 runtime 5.29.6". The image installed `sentencepiece 0.2.3`, whose bundled `sentencepiece_model_pb2.py` was generated with protobuf 7.36 and checks the runtime at import; protobuf is kept below 6 (5.29.6). The laptop has `sentencepiece 0.2.2`, whose file has no such check, so it never showed there.
- **Checked on the server image** in a throw-away container with the server's model cache: 0.2.3 + 5.29.6 fails as above; 0.2.2 + 5.29.6 loads the hrl tokenizer.
- **Fix:** `sentencepiece>=0.2,<0.2.3` (the laptop's tested pair); a test checks that the two pins fit together (fails without the change). Not chosen: protobuf 7, which is untested with transformers 4.57 here.

### 2026-12-02 19:19 - The English model B-noFIN is public on the Hugging Face Hub (D11 decided)
- **Decision (owner, 2 Dec):** publish the weights trained partly on CoNLL-2003 (D11). The annotations are free to use; the Reuters text is not part of the model or the repository; publishing weights trained on CoNLL is the usual practice (for example `dslim/bert-base-NER`).
- **Published:** https://huggingface.co/muskan-424/distilroberta-ner-english-b-nofin, public, Apache-2.0, seed 1 (`B_noFIN_plain_s1`) with `evaluation/MODEL_CARD_B_noFIN.md` as its README. The uploaded `model.safetensors` has the same SHA-256 as the copy used for every result in this log (`D:/models/b-nofin-s1`, 3812ad29...), checked on the hub after the upload; the repository can be read without a login.
- **Effect:** until now every installation without a local copy fell back to `dslim/bert-base-NER` (the AWS server and the laptop included). Both were restarted: `/health/models` shows `english-b-nofin` loaded and no fallback in use.
- **Changed here:** the model card's licence paragraph (the same text as on the hub), THIRD_PARTY_NOTICES (link, licence, decision) and the registry note. No code changes.

### 2026-12-02 19:35 - The backend updates itself from main after CI passed (pull-based deploy)
- **Why:** Vercel deploys the frontend from `main` by itself, but the backend on the server was updated by hand after every merge (backup, pull, build, restart). Until that is done the new frontend can call routes the old backend does not have.
- **Choice (owner):** pull, not push. The AWS security group lets SSH in only from the owner's IP, and GitHub's runners use changing addresses; a GitHub Action over SSH would need port 22 open to everyone and a deploy key stored on GitHub. Instead the server asks GitHub.
- **`deploy/oracle/autodeploy.sh`** (systemd `autodeploy.timer`, every 5 minutes): lock; fetch; nothing new = quiet exit; stop if a tracked file was edited on the server or `main` is not a fast-forward; read the commit's check runs from the public GitHub API and continue only when `backend (3.11)`, `backend (3.12)` and `frontend` all succeeded (waiting = try later, failed = remember and skip); back up PostgreSQL and MongoDB (newest 20 kept); fast-forward, build, restart; wait until every preloaded model is ready. On failure: back to the previous commit, and the failed commit is not tried again. Database changes are not undone by a roll-back (the backups are). The whole script is one function, so a pull that changes it while it runs is safe.
- **Checked:** `bash -n` and `--dry-run` on the server (it read the CI of `main` d16ca16 as passed and changed nothing); 4 tests (`test_autodeploy.py`: the required checks equal the job names in `ci.yml`, the order backup -> update -> roll-back, the units). `.gitattributes` keeps shell scripts and units LF.

### 2026-12-02 19:58 - Auto-deploy: the first real run found a wrong health check (fixed before it could roll back)
- **What happened:** after PR #24 the script was run once by hand on the server. It read the CI of a79d91f as passed, backed up both databases, fast-forwarded and restarted the backend, then waited for `http://127.0.0.1:8000/health/models` **on the host**. In `deploy/oracle/docker-compose.yml` the backend is only `expose`d to Caddy, never published, so that address never answers: after 10 minutes the script would have called a good deploy failed and rolled it back. It was stopped by hand while waiting (no roll-back, no failed-commit mark); the server ran a79d91f and `/health/models` was ready through Caddy. My earlier hand checks on the server had the same mistake (they only waited longer).
- **Fix:** the health check runs inside the backend container (`docker compose exec -T backend python ...`); the backups use `docker compose exec` too, so no container name (`oracle-...`) is written into the script; `--check` runs only the health check. A test fails if the script asks the host port while the compose file does not publish it, or names containers (it fails on the old script).
- **Checked on the server, without deploying:** `bash -n`; `--check` ready at once; `--dry-run`; both backups through compose (17 tables). The timer is not enabled yet: it would run the copy in the clone, which still has the old check, until this fix is merged.

### 2026-12-03 22:10 - Entity correction on the Annotate and Review pages (PR #26)
- **Why:** the HiNER paper (Murthy et al., LREC 2022), one of our Hindi test sets, shows the CFILT "Named Entity Recognition and Correction Tool" used to build it (Figure 2): model pre-annotation, then human correction sentence by sentence (colour-coded tags; Clear Tag, Previous, Next, Tag Sentence, Save; tag legend with Doubt and "Add new label"). Our tool had no way to correct an entity except editing a JSON array on the Review page. With strict F1 0.76-0.83 for Hindi (HiNER / Naamapadam), correction is a core annotation step, not an extra.
- **What (frontend only; no API or schema change):** `frontend/src/utils/entityEdit.ts` (pure logic) and `frontend/src/components/EntityEditor.tsx`, used by `HomeScreen` and `ReviewScreen`.
  - Entities are normalised to placed, non-overlapping spans: `start`/`end` checked against the text (leading/trailing white space trimmed, `B-`/`I-` prefixes removed); an entity without offsets is placed at the first untaken occurrence of its word, otherwise dropped; on overlap the earlier (then longer) span wins. `word` is rewritten as `text.slice(start, end)`.
  - Sentence split at `.!?` + danda / double danda / CJK full stops followed by white space, and at line breaks; a boundary inside a model entity is removed. Tokens for click selection: `\p{L}\p{M}\p{N}` runs plus ZWJ/ZWNJ (Indic words stay whole), one token per Han/Hiragana/Katakana character, single punctuation marks; tokens are built only in the gaps between entities, so misaligned model offsets cannot produce half-selected entities.
  - Operations: relabel (sets `manual: true`, drops `score`), add span (replaces overlapping entities, `manual: true`), remove, `doubt: true` toggle (label kept, instead of a separate DOUBT label), clear a sentence, Tag Sentence (`POST /api/ner` on the sentence text, offsets shifted by the sentence start, replaces that sentence's entities). Undo history of 50 states. Custom labels follow the task-label rule `^[A-Za-z][A-Za-z0-9_-]{0,19}$`, upper-cased, stored per device (AsyncStorage). Saved fields: `entity_group, word, start, end`, optional `score, manual, doubt`.
  - Annotate: shown after text-mode NER (all entities placed, or none); document summaries (aggregated entities with `count`, no offsets) keep the list. Save = `PUT /api/annotations/{id}` (`annotations.edit`), or `POST` if the analysis was not saved. Without `annotations.edit` the view is read-only.
  - Review: "Correct entities" loads the full entry and saves with `PATCH /api/annotations/{id}` (resets `review_status` to pending, unchanged behaviour). The JSON entity textarea is removed.
- **Bug fixed (Review, pre-existing):** `/api/review` returns `original_text[:LIST_TEXT_CHARS]` (20,000) and `ner_tags[:LIST_MAX_ENTITIES]` (200). The Edit form was filled from that clipped item and PATCHed `original_text` and `ner_tags` back, which could truncate long entries' text and drop every entity after the 200th. Edit and Correct entities now fetch `GET /api/annotations/{id}` (unclipped) first. A changed text re-places placed entities by word (entities whose word is gone are dropped and counted in the toast); aggregated summaries are not touched.
- **Export:** `training_export` already uses offsets and the label as given, so corrected and custom labels reach CoNLL/JSONL (e.g. `B-LANGUAGE`, `B-MISC I-MISC`); the `manual`/`doubt` flags are not exported.
- **Checked:** `tsc --noEmit`; `expo export --platform web`; 13 assertions on `entityEdit.ts` (compiled with tsc, run in Node: placement incl. leading-space offsets and unplaced words, danda split, no split inside an entity, Devanagari tokens, CJK tokens, relabel/add/overlap/doubt/clear/replace, label validation, saved fields); headless Edge driven over the DevTools protocol against a throw-away backend (SQLite + a separate Mongo database, both deleted afterwards, real `indicbert-hi` model): Annotate (NER on the HiNER figure sentence: 6 entities, अम्मान LOC 0.96; new label LANGUAGE on अरबी, phrase `१२ लाख` MISC, Doubt, Remove, Undo, Clear Tags, Tag Sentence, Save; saved tags and CoNLL read back through the API) and Review (PER->LOC correction; a 250-entity entry keeps 250 after saving; summary refused; inserting text before the entities shifts their offsets correctly). CI green on the PR; Vercel production deployed 03a63f8.
- **Limits:** no correction for document summaries or on the Tasks page; custom labels are per device; corrections do not feed back into a model; no user test yet.

### 2026-12-05 18:30 - Admin security: failed-login limit, change password, owner reset, co-admins (PR #28)
- **Why:** a teammate could not log in as admin on her own laptop with the owner's ADMIN_* values, and users created on one laptop did not appear on another. Cause: every installation has its own database, and `seed_admin_from_env()` creates the admin in the database of the backend that reads that `.env`; this is expected for a self-hosted project and does not affect the live site (its JWT secret, databases and single admin are only on the server; the databases are not published, only Caddy's 80/443). The review of the live admin found three gaps: unlimited password guessing on `/api/auth/login`, no way to change a password, and sharing the single admin login as the only way to give teammates the admin portal.
- **Failed-login limit:** in-memory sliding window (`_LOGIN_FAILS`, one uvicorn worker): keys `(address, username)` with `LOGIN_MAX_FAILURES` (5) and `address` with `LOGIN_MAX_FAILURES_PER_IP` (30) within `LOGIN_WINDOW_SECONDS` (900). Checked before the password, so a blocked caller gets 429 with `Retry-After` even with the right password; a successful login clears the account key. The address is part of the account key, so failures from one address cannot lock the owner out from another (no lock-out DoS). `deploy/oracle/docker-compose.yml` sets `FORWARDED_ALLOW_IPS: "*"` so uvicorn takes the client address from Caddy's `X-Forwarded-For` (safe because the backend is only `expose`d to Caddy); without it every visitor would share Caddy's address. Counts are lost on restart; distributed guessing is only slowed by bcrypt.
- **Change password:** `POST /api/auth/change-password` (any authenticated account, also one waiting for approval; added to the self-service routes of the every-route test): verifies the current password (failures limited with the same mechanism), 8-72 bytes, different from the current one; new bcrypt hash + `session_version + 1` end every other token (fingerprint and version checks in `get_current_user`); returns a new token. Frontend: `ChangePassword` in My Access, which stores the new token.
- **Owner reset:** `backend/reset_admin_password.py` sets the ADMIN_USERNAME account's password to `ADMIN_PASSWORD`, re-enables it and bumps `session_version`; it refuses (exit 1) when the name belongs to a normal account (same rule as the seed) and needs 8-72 bytes (exit 2). Needed because the seed never changes an existing admin's password. In Docker the container must be recreated after editing `.env` before running it (docs corrected in this entry's PR).
- **Co-admins:** new column `users.portal_admin` (migration list). `_is_coadmin` = flag set, not the owner, not disabled; `require_admin` now admits owner or co-admin; `require_owner` for `PATCH /api/admin/users/{id}/portal`; `require_admin_for_account` on all nine `/api/admin/users/{user_id}...` routes and `_guard_target` on task-work open/approve/return/remove, rental decisions, opening a saved text and copying work as a shared example; the admin list of saved texts excludes protected accounts for co-admins. Protected = the owner or any co-admin, including the caller (no self-review). The role stays `user`, so startup's single-admin demotion never touches co-admins. `/api/auth/me` reports `is_owner`, `portal_admin`; the overview counts co-admins; the activity query lists a co-admin's own actions. Frontend: OWNER / CO-ADMIN badges, owner-only Make/Remove co-admin, locked rows for co-admins, Admin Panel in the menu, a banner that says the Admin Panel works for a co-admin without a policy.
- **Checked:** 23 new tests (`test_admin_security.py`; among them every `/api/admin/users/{user_id}` route returns 403 for a co-admin against the owner, another co-admin and itself; the seed keeps co-admins; the reset script on owner / normal account / short password); the full suite 579 passed, 3 skipped; CI green; headless Edge against a throw-away backend (owner makes a co-admin; locked rows; password change keeps this login, old token 401; login page shows the 429 message). The co-admin banner text change was type-checked only.

### 2026-12-06 - Normal accounts without approval, rented IDs chosen at registration, daily limit (PR #30)
- **Why (owner, D16):** since PR #19 (D12) every new account waited with policy `none` until the admin approved it, so every account behaved like a rented ID. Wanted: a normal account that needs no approval (the admin can still assign tasks and see the activity) and a rented ID that needs approval. Owner's choices: normal = Annotator + `documents.upload` + `export.use`; a daily limit for normal accounts because the live site is public; the type chosen on the register page; waiting accounts become normal.
- **Registration:** `UserRegister` gained `account_type` (`normal` default | `rented`), `rental_days` (1-3650, default 30), `rental_note` (<= 500). Normal: `_open_registration()` reads `OPEN_REGISTRATION_POLICY` (default `annotator`) and `OPEN_REGISTRATION_EXTRAS` (default `documents.upload,export.use`) per request and validates them with `access_policy.validate`; `none` restores approval for all, an invalid value is logged and yields `none`. Rented: policy `none` plus a pending `RentalRequestDB` in the same transaction (`flush` then add), approved through the existing decide endpoint (days, limits, policy). `users.signup_type` records the choice; the register activity row has it in `details`.
- **Daily limit:** normal accounts only (`_has_daily_limit`: not rented, not owner, not co-admin). `NORMAL_DAILY_MAX_ANALYSES` (50), `NORMAL_DAILY_MAX_CHARS` (200,000) per India-time day, 0 = off. `_reserve_daily` is one conditional `UPDATE` (as `_reserve_usage` for rentals): `day_analyses/day_chars` are reset through `CASE WHEN day_date = today` in the same statement, so the day rolls over without a job, and concurrent requests cannot pass the limit. Refusal: 429 with the counts. `_refund_usage` gives back the daily count (same day only) for non-rented accounts and the rental counts otherwise. Documents are charged with their full length up front (as for rentals), so a normal account can process at most ~200,000 document characters per day (~100,000 when also translated). New columns `day_date`, `day_analyses`, `day_chars`; `/api/auth/me` reports `daily_usage` and `signup_type`.
- **Upgrade (one-time):** `_add_signup_type_column()` runs only when the column is missing (the `_add_access_policy_column` pattern): sets `signup_type='normal'`, then `_open_waiting_accounts()` gives the open-registration policy to accounts with policy `none`/NULL that are not the owner, not rented, active, without any rental request and without an `admin.access` activity row. Limitation found by a test: setting `none` on an account that already had `none` changes nothing, so it is not logged and cannot be told apart from an untouched account; it is opened too.
- **Frontend:** account-type cards and rental days/note on the register page (now a ScrollView), "Today's usage" in My Access, `RENTED ID REQUESTED` badge in the admin list.
- **Checked:** `test_account_types.py` (13 tests); the existing suite keeps the old rule through `conftest.py` (`OPEN_REGISTRATION_POLICY=none`, limits 0); full suite 592 passed, 3 skipped; CI green; headless Edge against a throw-away backend (normal registration active at once with 0 / 50 analyses shown; rented registration pending with its 15-day request and note at the admin; the badge).
- **Not covered:** e-mail addresses are not verified, so one person can open several normal accounts; mitigation is `OPEN_REGISTRATION_POLICY=none` or a later e-mail check / CAPTCHA.

### 2026-12-07 00:45 - Browser tab title; tests that used the UTC date (PR #32)
- **Tab title:** the web page `<title>` was "AI", the Expo template name still in `frontend/app.json` (`expo.name`). Set `expo.name` and `expo.web.name` to "Language Annotation Tool"; `slug` unchanged. Checked with `npx expo export --platform web`: `index.html` has `<title>Language Annotation Tool</title>`.
- **Test bug found by the PR's CI (run 18:56 UTC = 00:26 IST):** `test_shared_annotations.py::test_access_ends_like_files_and_the_copy_in_the_history_stays`, `test_shared_files.py::test_sending_checks_that_nothing_changed_since_the_preview` and `test_tasks.py::test_work_after_the_last_day_is_marked_late` sent `datetime.now(timezone.utc).date()` as a last day. `_last_day_utc()` validates last days against `datetime.now(IST).date()`, so between 00:00 and 05:30 IST (18:30-24:00 UTC) the UTC date is the previous India day and the request is refused with 400 ("The last day must be between today and 3650 days from now"). The server is correct (last days are chosen in Indian time); the tests now use `datetime.now(timezone(timedelta(hours=5, minutes=30))).date()`. No other test takes today's date in UTC without a positive offset in days.
- **Checked:** the three test files pass on the laptop at 00:30 IST (inside the failing window); CI green on Python 3.11 and 3.12. 595 tests (592 pass in CI, 3 skipped).

### 2026-12-07 02:05 - The admin's Rent form shows and answers the user's ID rent request (PR #34)
- **Why (owner):** a rented-ID registration (PR #30) creates a pending `RentalRequestDB` with `requested_days` and `note`, but only the Rent Requests tab showed it. The user card's "Rent ID" button opened the grant form (`POST /api/admin/users/{id}/rent`) with `duration_days` fixed at 30 and no reference to the request; after a grant the request stayed `pending` (and the user could not file a new one, because only one pending request is allowed).
- **Backend:** `_pending_requests(db, user_ids=None)` returns the newest pending request per user (one query). `GET /api/admin/users` and `_admin_user_out` (the reply of the rent endpoints) add `pending_request` (`_rental_request_to_dict` or `null`). `AdminRentGrant` gained `request_id` and `admin_note`. In `admin_grant_or_renew_rent`: a `request_id` that is not the user's current pending request gives 409 (answered meanwhile, e.g. through `/decide` or by a co-admin); when the user has a pending request, every pending request of that user is set to `approved` with `reviewed_by`, `reviewed_at` and `admin_note` (<= 500), also when `request_id` was not sent, so no request stays pending after a grant. The rental log action is then `approved_request` (as in `/decide`) with details "Approved request #N for D days (as asked | asked R days, plan)", and the activity log gets `admin.request_approved` with `ref_id`; otherwise `granted`/`renewed` as before. No schema change.
- **Frontend (`AdminScreen.tsx`):** user card shows "Asked for an ID: N days" (offer, limits, note) and the button "Review request (Nd)"; the rent modal shows the request (days, plan, limits, note, date), is prefilled from it (`fillFromRequest`: days, plan, offered amount if > 0, requested limits), warns when `duration_days` differs ("You are giving X days instead of R" + "Use their request"), labels the submit "Approve as asked" / "Approve with changes", adds "Reject request" (opens the existing decide modal with `rejected`) and an optional message to the user; it sends `request_id` and `admin_note`.
- **Checked:** `test_rent_form_answers_request.py` (6 tests: list shows the request; approve as asked closes it and the user sees the message; changed days logged as "asked 10 days"; grant without `request_id` still closes it; 409 after the request was rejected; plain renewal still logged `renewed`); CI 599 passed, 2 skipped (Python 3.11 and 3.12); `tsc` and web export; headless Edge (CDP) against a throw-away backend: registration with 10 days -> card and modal show 10 days and the note -> 15 days shows the warning and "Approve with changes" -> "Use their request" restores 10 -> "Approve as asked" -> 10-day rental active, request approved, `/api/rental/status` shows `approved` with the admin's message.

### 2026-12-07 02:15 - Check and correct documents line by line, row by row or column by column (PR #36)
- **Why:** the mentor asked how a long document is annotated; the correction editor (PR #26) worked only for typed text, and an analysed document showed only an entity summary. Wanted: PDF line by line, Excel row by row or column by column, with progress that is kept.
- **Layout kept at extraction:** `doc_extract.extract_with_layout(path, name) -> (text, info, layout)` (`extract_text` is a wrapper with the old result). PDF: `{"kind": "pages", "pages": [[page_no, start], ...]}`. XLSX / CSV / TSV: `{"kind": "table", "sheets": [...], "cells": [[start, end, sheet, row, col], ...]}` (row/col 1-based as in the file; a cell's white space and NUL are flattened, so a cell is always on one line; cells joined by ` | `). Offsets are remapped through `_tidy` by the n-th visible character. More than `MAX_LAYOUT_CELLS` (200,000) cells -> no layout. Other formats: none.
- **Storage:** Mongo `ner_tags` document gains `layout_json` (compact JSON string, against the 16 MB document limit), `checked` (merged `[start, end]` ranges, at most 200,000, validated against the text length, 400 otherwise) and `checked_percent` (share of visible non-white-space characters covered). List and single reads project `layout_json` and `checked` out. `GET /api/annotations/{id}/structure` (owner, `annotations.view`) returns layout, checked ranges and percent; 503 if Mongo is down. PUT / PATCH accept `checked`; a changed `original_text` `$unset`s layout and progress. Shared files keep the layout next to the file (`{disk}.layout`), deleted with it. Admin list, admin user details and `/api/review` carry `checked_percent`.
- **Review status:** PUT with `checked` only keeps `review_status`; PATCH with corrected entities resets it to pending (unchanged rule).
- **Entities across breaks:** the NER pipeline reads the document as one stream and produced spans such as `"Delhi.\nInfosys"`, `"View\nSatya"`, `"Redmond\nMukesh"` (also across ` | ` cell separators). `_split_at_breaks(text, entities, layout)` in the document job cuts such spans at `\n` (and ` | ` for tables), trims each part and drops parts without a `\w` character; label and score are kept.
- **Frontend:** `utils/docSegments.ts` (units: lines with page label, sentences, rows from the cell table, the cells of one column below the header row; checked-range merge / add / remove; a unit is checked when every visible character is covered, so a row checked in row mode is checked in column mode too); `components/DocumentEditor.tsx` (loads the entry and its structure, mode and column chips); `EntityEditor` gained `segments`, `unitName`, `initialChecked`, "Mark {unit} checked, next" (saves at once), "Next unchecked", "Go to {unit} #", and opens at the first unchecked unit. A unit boundary never cuts an entity (line units joined across an entity, as sentences). Annotate: "Check and correct line by line / sentence by sentence" or "row by row / column by column" after a document analysis; Review: "Correct entities" opens the same editor for document entries; "N% checked" badges in Review and admin.
- **Checked:** `tests/test_document_structure.py` (22 tests: CSV / XLSX cell offsets incl. multi-line and empty cells, PDF page starts, `_remap`, no layout for other formats or too many cells, structure endpoint owner-only, range merge and percent, bad ranges rejected, text change drops layout and progress on PUT and PATCH, review status rules, shared-file layout lifecycle, `_split_at_breaks`); `conftest.FakeCollection` gained projections and `$unset`; full suite passes (623 tests on main after the merge); `tsc --noEmit`; headless Edge against a throw-away backend (CSV: row editor, tag a header word MISC, mark checked -> `[[0, 21]]`, 15%; column "B - company (3)" and its cells. PDF on Review: page / line labels, sentence mode, marking checked keeps Approved, badge).
- **Limits:** PDF text is reflowed by the extractor, so a "line" is a paragraph, heading or list item, not a printed line. Spreadsheets analysed before this change have no cell places: row mode falls back to text lines, column mode needs a new analysis. Large documents are paged one unit at a time; no search inside the document yet.

### 2026-12-07 02:45 - Search in the correction editor; switching between bulk-uploaded files (PR #38)
- **Why:** remainder of the plan to make the correction editor work for every input (PR #36 covered the document editor itself, Go to #, Next unchecked and the undo cap). Open points: no way to reach the relevant entities of a long document except stepping unit by unit, and the bulk-upload card offered no way to switch files (only `uploaded[0]` could be analysed).
- **Editor (`EntityEditor.tsx`), for every caller (typed text sentences and document lines / sentences / rows / cells):** a find row with "Next doubt (n)" (entities with `doubt`), "Low score < 60% (n)" (`isLowScore`: `score < LOW_SCORE = 0.6` and not `manual`), "Find a word" and "Go to {unit} #" (previously only shown with `initialChecked`, i.e. documents). Next doubt / Low score first take the next flagged entity after the selected one inside the current unit, then the first flagged entity of the following units (cyclic), and select it. Find is case-insensitive; a new query starts at the current unit (`from = idx - 1`), a repeated press continues after it; the matched span is highlighted (token / gap background `#fde68a`, entity outlined `#f59e0b`) and the notice reports the unit label and the number of matches (capped at 10,000).
- **Helpers (`utils/entityEdit.ts`):** `findAll(text, query, limit)` (non-overlapping, lower-cased search; falls back to the raw text if lower-casing changed the length, so offsets stay valid), `firstMarkIn(unit, marks)` (binary search over marks sorted by start, non-overlapping: first mark with `end > unit.start`, accepted if `start < unit.end`), `nextUnitWith(units, from, marks)` (O(U log M); units need not be in text order, e.g. the cells of a column, and marks outside every unit are ignored).
- **Bulk upload (`HomeScreen.tsx`):** the uploaded files are chips (selected, character count or "analysed"); `docJobs` ref maps `doc_id -> finished job`, filled when a document job completes; `switchDoc` resets the results and re-applies the stored job (`applyJobResult(j, quiet = true)`, no toast) or sets the detected language; confirm when the document editor has unsaved changes; disabled while a job runs. `removeDoc` drops the file from the bulk list and its stored job; a single upload or an inline .txt hides the list. Fix: the bulk handler is a `useCallback([])`, so it saw the first render's `doc` and never cleared the earlier result; it now uses `docRef` and calls `resetResults()`.
- **Checked:** `tsc --noEmit`; 21 logic checks of the helpers (case, Hindi, limit, non-overlap, wrap-around, current unit skipped, cells out of order, marks outside units, binary search over 1,000 marks, `isLowScore`, `lineSegments` + `findAll`); headless Edge against a throw-away backend (port 8012, own SQLite and Mongo database, both removed): 27/27 (bulk upload of 3 files, analyse, switch and back without a toast, document editor, Find from the current line then the next, entity outline and word highlight, missing word, Doubt + Next doubt, Go to, unsaved-changes confirm, Remove, typed text Find / Go to sentence). CI green (backend 3.11 / 3.12, frontend, Vercel preview). No backend change: 623 backend tests unchanged.
- **Limits:** Low score was not exercised in the browser (all test entities scored >= 0.6); it shares `nextFlagged` with Next doubt. The per-file results live in the page only (a reload loses the switcher; History keeps the results). History and Tasks still do not open the editor.

### 2026-12-07 03:25 - Correction editor on History and in My Tasks; task drafts keep Doubt (PR #41)
- **Why:** last step of the plan to use the correction editor for every input (after #36 and #38). History showed only an entity list; My Tasks offered Remove and Add-by-word only (no relabelling, no context).
- **History (`HistoryScreen.tsx`):** "Check and correct entities" opens `DocumentEditor` on the saved entry (it loads the full entry and `/structure` itself, so the clipped list view does not matter); read-only ("Look at the entities in the text") without `annotations.edit`. Saving uses `saveWithReviewRule` (new export of `DocumentEditor.tsx`, the Review page's rule): changed entities -> PATCH (review status -> pending), checked ranges only -> PUT (status kept). A clipped (truncated) list entry keeps its clipped `ner_tags` in the list. Collapsing the card, switching entries or deleting with unsaved corrections asks first (web).
- **My Tasks (`TasksScreen.tsx`):** for `ner` / `both` tasks the whole text is read from all pages of `GET /api/tasks/{id}/text` (<= `TASK_MAX_CHARS` 100,000) and `EntityEditor` runs on it with `lineSegments(text, null, placed)` or `sentenceSegments` (default: lines if there are at least two). The editor's Save PUTs `{version, entities}` to `/api/tasks/{id}/draft` without remounting (keeps position and undo); the page's Save is "Save translation"; Submit first PUTs unsaved entities and/or translation; Run is disabled while anything is unsaved; a run result, a page save or a submit remounts the editor with the stored draft. Submitted work is read-only; approved work (text closed, 403) and drafts with unplaced entities keep the old list. Tag Line uses `/api/ner` with the task's source language.
- **Backend:** `_clean_task_entities` keeps `doubt: true` (only the boolean `true`); the admin's work view (`AdminTasks.tsx`) shows doubtful entities in red with "DOUBT" and a count; "added by the user" -> "tagged by the user" (manual also covers relabelled entities).
- **Safety:** `DocumentEditor` refuses entries whose entities have no places (summary-only) instead of placing them by first occurrence.
- **Checked:** new `test_editor_corrections_keep_doubt_and_who_made_them` (score rounded to 4 places, manual without score, `doubt: "yes"` ignored, sorted by place, admin view keeps Doubt); `tests/test_tasks.py` 18 passed; CI: 622 passed, 2 skipped (Python 3.11 and 3.12), frontend check, Vercel preview; `tsc --noEmit`.
- **Limits:** no headless-browser run for this PR (late; the full local suite also hit a 10-minute limit at 92% without a failure, CI ran it completely). Task drafts have no "checked" progress (no storage for it on assignments).
