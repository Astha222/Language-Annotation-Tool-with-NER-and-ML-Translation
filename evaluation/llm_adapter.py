"""Make an LLM (Gemini or Claude, through backend/llm_provider.py) look like a Hugging Face NER pipeline, so run_all.py and eval_ner.py
score it with exactly the same code, test sets and confidence intervals as our own models.

    python evaluation/run_all.py --models "gemini=llm:gemini" --datasets wnut2017 --n 200
    python evaluation/run_all.py --models "app,claude=llm:claude" --datasets conll2003,wnut2017 --n 200

Needs GEMINI_API_KEY or ANTHROPIC_API_KEY (backend/.env is read). The model is GEMINI_MODEL / CLAUDE_MODEL.

How it works: the sentences of a batch (LLM_BATCH, default 16) go to the LLM in ONE request, which asks for person, organization
and location entities copied exactly from each sentence; each returned word is then found in its sentence (llm_provider.place),
in the order given. An LLM gives no confidence score, so every entity gets 1.0 (a score threshold has no effect).
Rate limits (Gemini's free tier limits requests per minute and per day) are waited out: up to LLM_RETRIES (default 6) waits of
30 s, 60 s, ... per batch; then the run stops with the error, rather than scoring a half-empty run.
Words the LLM returned that are not in the sentence are counted and printed (like the GLiNER adapter's "unresolved").
"""
import os
import time

import llm_provider as llm


class LLMPipeline:
    def __init__(self, provider, lang):
        if not llm.is_configured(provider):
            raise SystemExit(f"{llm.KEY_VARS.get(provider, provider)} is not set (add it to backend/.env)")
        self.provider, self.lang = provider, lang
        self.batch = max(1, int(os.getenv("LLM_BATCH", "16")))
        self.retries = max(0, int(os.getenv("LLM_RETRIES", "6")))
        self.recovered = 0              # same counters as gliner_adapter.GlinerPipeline, printed by run_all.py
        self.unresolved = 0
        self.unresolved_examples = []
        self.requests = 0
        self.name = f"{provider}:{llm.model_name(provider)}"

    def _ask(self, texts):
        for attempt in range(self.retries + 1):
            try:
                self.requests += 1
                stats = {}
                out = llm.ner_batch(texts, self.lang, provider=self.provider, stats=stats)
                for word in stats.get("missing", []):
                    self.unresolved += 1
                    if len(self.unresolved_examples) < 10:
                        self.unresolved_examples.append((word, " | ".join(texts)[:120]))
                return out
            except llm.LLMRateLimited as e:
                if attempt == self.retries:
                    raise
                wait = 30 * (attempt + 1)
                print(f"  {self.provider}: {e}; waiting {wait}s", flush=True)
                time.sleep(wait)

    def __call__(self, texts, batch_size=16, **_ignored):
        """Same shape as a pipeline: a list of texts in, a list of entity lists out."""
        single = isinstance(texts, str)
        texts = [texts] if single else list(texts)
        out = []
        for i in range(0, len(texts), self.batch):
            out.extend(self._ask(texts[i:i + self.batch]))
        return out[0] if single else out
