"""The LLM adapter: pipeline shape, batching into one request, waiting out rate limits, counting words that are not in the
sentence, and the hook in eval_ner.make_pipeline. llm_provider.ner_batch is replaced by a stand-in; no LLM is called."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "backend"))

import llm_provider as llm  # noqa: E402


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_BATCH", "2")
    calls = []

    def fake(texts, lang=None, provider=None, labels=None, stats=None):
        calls.append((list(texts), lang, provider))
        if stats is not None:
            stats["missing"] = ["Ghost"]
        return [[{"entity_group": "PER", "start": 0, "end": 5, "word": t[:5], "score": 1.0}] for t in texts]

    monkeypatch.setattr(llm, "ner_batch", fake)
    monkeypatch.setattr("time.sleep", lambda s: None)
    import llm_adapter
    return llm_adapter, calls


def test_batches_go_out_as_one_request_each(adapter):
    mod, calls = adapter
    nlp = mod.LLMPipeline("gemini", "hi")
    out = nlp(["Rahul went home.", "Priya stayed.", "Amit left."], batch_size=16, aggregation_strategy="simple")
    assert [o[0]["word"] for o in out] == ["Rahul", "Priya", "Amit "]
    assert [c[0] for c in calls] == [["Rahul went home.", "Priya stayed."], ["Amit left."]] and calls[0][1:] == ("hi", "gemini")
    assert nlp.requests == 2 and nlp.unresolved == 2 and nlp.name == "gemini:gemini-3.5-flash-lite"
    assert nlp("Rahul.")[0]["word"] == "Rahul"                                  # a single string gives one list


def test_rate_limits_are_waited_out_then_given_up(adapter, monkeypatch):
    mod, _ = adapter
    tries = []

    def limited(*a, **k):
        tries.append(1)
        raise llm.LLMRateLimited("quota")
    monkeypatch.setattr(llm, "ner_batch", limited)
    monkeypatch.setenv("LLM_RETRIES", "2")
    with pytest.raises(llm.LLMRateLimited):
        mod.LLMPipeline("gemini", "en")(["Rahul."])
    assert len(tries) == 3


def test_without_a_key_the_run_stops(monkeypatch):
    import llm_adapter
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        llm_adapter.LLMPipeline("claude", "en")


def test_run_all_routes_llm_names_to_the_adapter(adapter):
    import eval_ner
    nlp, shown = eval_ner.make_pipeline(None, "hi", "llm:gemini")
    assert shown == "gemini:gemini-3.5-flash-lite" and nlp.lang == "hi"
    assert eval_ner.make_pipeline(None, "hi", "llm:gemini")[0] is nlp and eval_ner.make_pipeline(None, "en", "llm:gemini")[0] is not nlp
