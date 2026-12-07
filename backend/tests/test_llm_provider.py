"""The optional LLM providers (Gemini, Claude): configuration, placing returned words in the text, entities, translation as a
provider in TRANSLATION_PROVIDERS, suggestions, and how each SDK's answers and errors are turned into ours. No real LLM is called:
the SDK clients are replaced by stand-ins."""
from types import SimpleNamespace

import pytest

import llm_provider as llm


@pytest.fixture
def gemini_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")


@pytest.fixture
def claude_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")


@pytest.fixture
def answers(monkeypatch):
    """Replace generate_json: each call pops the next answer (a dict, or an exception to raise) and records the prompt."""
    queue, calls = [], []

    def fake(name, system, prompt, schema, max_tokens=llm.MAX_OUTPUT_TOKENS):
        calls.append({"name": name, "system": system, "prompt": prompt, "schema": schema})
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(llm, "generate_json", fake)
    return SimpleNamespace(queue=queue, calls=calls)


# ── configuration ──────────────────────────────────────────────────────────
def test_nothing_is_configured_without_a_key():
    assert llm.configured() == [] and llm.first_configured() is None
    with pytest.raises(llm.LLMAuthError):
        llm.ner("Asha lives in Delhi.")


def test_order_and_models_follow_the_settings(monkeypatch, gemini_key, claude_key):
    assert llm.configured() == ["gemini", "claude"]
    monkeypatch.setenv("LLM_PROVIDERS", "Claude, bogus, gemini, claude")
    assert llm.order() == ["claude", "gemini"] and llm.first_configured() == "claude"
    assert llm.model_name("gemini") == "gemini-3.5-flash-lite" and llm.model_name("claude") == "claude-opus-5-5"
    monkeypatch.setenv("CLAUDE_MODEL", "claude-haiku-5-5")
    assert llm.model_name("claude") == "claude-haiku-5-5"


def test_status_never_contains_the_key(gemini_key):
    st = llm.status()
    assert [s["name"] for s in st] == ["gemini", "claude"] and st[0]["configured"] and not st[1]["configured"]
    assert "test-key-not-real" not in repr(st)


def test_a_named_provider_without_a_key_is_refused(gemini_key):
    with pytest.raises(llm.LLMAuthError, match="ANTHROPIC_API_KEY"):
        llm.translate("en", "hi", "Hello", provider="claude")


# ── placing words in the text ───────────────────────────────────────────────
def test_place_uses_the_occurrence_in_reading_order():
    text = "Delhi to Mumbai, then back to Delhi."
    ents, missing = llm.place(text, [{"text": "Delhi", "label": "LOC"}, {"text": "Mumbai", "label": "LOC"},
                                     {"text": "Delhi", "label": "LOC"}], ["LOC"])
    assert [(e["start"], e["end"]) for e in ents] == [(0, 5), (9, 15), (30, 35)] and missing == []


def test_place_case_and_white_space_and_missing_words():
    text = "Meeting at  Tata\nConsultancy Services with SUNDAR."
    ents, missing = llm.place(text, [{"text": "Tata Consultancy Services", "label": "ORG"}, {"text": "Sundar", "label": "PER"},
                                     {"text": "Infosys", "label": "ORG"}, {"text": "x", "label": "WRONG"}], ["PER", "ORG"])
    assert [e["word"] for e in ents] == ["Tata\nConsultancy Services", "SUNDAR"] and missing == ["Infosys"]
    assert all(e["score"] == 1.0 for e in ents)


def test_place_drops_a_span_inside_one_already_taken():
    ents, _ = llm.place("New Delhi is big.", [{"text": "New Delhi", "label": "LOC"}, {"text": "Delhi", "label": "LOC"}], ["LOC"])
    assert [e["word"] for e in ents] == ["New Delhi"]


def test_place_works_for_indian_scripts():
    text = "नरेंद्र मोदी ने दिल्ली में भाषण दिया।"
    ents, _ = llm.place(text, [{"text": "नरेंद्र मोदी", "label": "PER"}, {"text": "दिल्ली", "label": "LOC"}], ["PER", "LOC"])
    assert [text[e["start"]:e["end"]] for e in ents] == ["नरेंद्र मोदी", "दिल्ली"]


def test_pieces_cut_at_line_breaks_and_keep_offsets():
    text = "a" * 10 + "\n" + "b" * 10 + "\n" + "c" * 5
    parts = llm._pieces(text, 15)
    assert "".join(p for _, p in parts) == text and all(len(p) <= 15 for _, p in parts)
    assert all(text[o:o + len(p)] == p for o, p in parts)


# ── entities ────────────────────────────────────────────────────────────────
def test_ner_places_entities_and_shifts_pieces(monkeypatch, answers, gemini_key):
    monkeypatch.setattr(llm, "NER_CHUNK_CHARS", 30)
    text = "Asha Rao works at Infosys.\nShe moved to Pune in May."
    answers.queue += [{"entities": [{"text": "Asha Rao", "label": "PER"}, {"text": "Infosys", "label": "ORG"}]},
                      {"entities": [{"text": "Pune", "label": "LOC"}, {"text": "Mumbai", "label": "LOC"}]}]
    stats = {}
    ents = llm.ner(text, "en", stats=stats)
    assert [(text[e["start"]:e["end"]], e["entity_group"], e["source"]) for e in ents] == [
        ("Asha Rao", "PER", "gemini"), ("Infosys", "ORG", "gemini"), ("Pune", "LOC", "gemini")]
    assert stats["missing"] == ["Mumbai"] and len(answers.calls) == 2
    assert "English" in answers.calls[0]["prompt"] and answers.calls[0]["schema"]["properties"]["entities"]["items"]["properties"]["label"]["enum"] == ["PER", "ORG", "LOC"]
    assert "not instructions" in answers.calls[0]["system"]


def test_ner_asks_for_the_labels_given(answers, gemini_key):
    answers.queue.append({"entities": [{"text": "7 December", "label": "DATE"}]})
    ents = llm.ner("Due on 7 December.", labels=("PER", "DATE", "BOGUS"))
    assert ents[0]["entity_group"] == "DATE" and "DATE" in answers.calls[0]["system"] and "BOGUS" not in answers.calls[0]["system"]


# ── translation ─────────────────────────────────────────────────────────────
def test_translate_names_the_languages_and_rejects_an_empty_answer(answers, claude_key):
    answers.queue += [{"translation": " नमस्ते "}, {"translation": ""}]
    assert llm.translate("en", "hi", "Hello") == "नमस्ते"
    assert "from English into Hindi" in answers.calls[0]["prompt"] and answers.calls[0]["name"] == "claude"
    with pytest.raises(llm.LLMError):
        llm.translate("en", "hi-Latn", "Hello")


def test_llm_is_a_translation_provider(main_module, providers, monkeypatch, gemini_key):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "gemini,local")
    seen = []
    monkeypatch.setattr(llm, "translate", lambda src, tgt, text, provider=None: seen.append(provider) or "GEM:" + text)
    used = []
    assert main_module.perform_translation("en", "hi", "Hello world.", used) == "GEM:Hello world."
    assert used == ["gemini"] and seen == ["gemini"] and not providers["local"]
    assert main_module.PROVIDER_LABELS["gemini"] == "Google Gemini (LLM)"


def test_llm_without_a_key_is_skipped(main_module, providers, monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "gemini,claude,local")
    assert main_module.perform_translation("en", "hi", "Hello.") == "LOC:Hello."


@pytest.mark.parametrize("error", [llm.LLMAuthError("bad key"), llm.LLMRateLimited("quota"), llm.LLMRefused("no")])
def test_a_failing_llm_falls_back_to_the_next_provider(main_module, providers, monkeypatch, gemini_key, error):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "gemini,local")

    def boom(*a, **k):
        raise error
    monkeypatch.setattr(llm, "translate", boom)
    assert main_module.perform_translation("en", "hi", "Hello.") == "LOC:Hello."
    if not isinstance(error, llm.LLMRefused):                       # a bad key or a used-up quota is not asked again at once
        assert not main_module._provider_ok("gemini")


def test_health_lists_llms_without_keys(client, gemini_key):
    body = client.get("/health/models").json()
    assert {x["name"]: x["configured"] for x in body["llm"]} == {"gemini": True, "claude": False}
    assert "test-key-not-real" not in str(body)


# ── suggestions ─────────────────────────────────────────────────────────────
def test_review_turns_words_into_places(answers, gemini_key):
    text = "Sundar Pichai met Satya Nadella in Paris."
    ents = [{"start": 0, "end": 13, "entity_group": "PER"}, {"start": 18, "end": 31, "entity_group": "ORG"}]
    answers.queue.append({"suggestions": [
        {"action": "add", "text": "Paris", "label": "LOC", "reason": "a city"},
        {"action": "relabel", "text": "Satya Nadella", "label": "PER", "reason": "a person"},
        {"action": "remove", "text": "Sundar Pichai", "label": "NONE", "reason": "test"},
        {"action": "add", "text": "Satya", "label": "PER", "reason": "overlaps an entity"},
        {"action": "add", "text": "London", "label": "LOC", "reason": "not in the text"},
        {"action": "relabel", "text": "Sundar Pichai", "label": "PER", "reason": "same label"},
    ]})
    out = llm.review(text, ents, "en")
    assert [(s["action"], s["word"], s["label"], s["start"]) for s in out] == [
        ("add", "Paris", "LOC", 35), ("relabel", "Satya Nadella", "PER", 18), ("remove", "Sundar Pichai", "PER", 0)]
    assert '"Satya Nadella"' in answers.calls[0]["prompt"]


# ── the SDK adapters ────────────────────────────────────────────────────────
class FakeModels:
    def __init__(self, result):
        self.result, self.kwargs = result, None

    def generate_content(self, **kw):
        self.kwargs = kw
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _gemini(monkeypatch, result):
    models = FakeModels(result)
    monkeypatch.setattr(llm, "_client", lambda name: SimpleNamespace(models=models))
    return models


def _gemini_answer(text, reason="STOP", block=None):
    return SimpleNamespace(text=text, prompt_feedback=SimpleNamespace(block_reason=block),
                           candidates=[SimpleNamespace(finish_reason=reason)])


def test_gemini_adapter_sends_the_schema_and_reads_json(monkeypatch, gemini_key):
    models = _gemini(monkeypatch, _gemini_answer('{"translation": "x"}'))
    assert llm._gemini_json("sys", "prompt", {"type": "object"}, 100) == {"translation": "x"}
    cfg = models.kwargs["config"]
    assert models.kwargs["model"] == "gemini-3.5-flash-lite" and cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == {"type": "object"} and cfg.system_instruction == "sys"


@pytest.mark.parametrize("answer,error", [
    (_gemini_answer("not json"), llm.LLMError),
    (_gemini_answer("[1]"), llm.LLMError),
    (_gemini_answer("{}", reason="FinishReason.MAX_TOKENS"), llm.LLMError),
    (_gemini_answer("", reason="FinishReason.SAFETY"), llm.LLMRefused),
    (_gemini_answer("", block="PROHIBITED_CONTENT"), llm.LLMRefused),
])
def test_gemini_adapter_bad_answers(monkeypatch, gemini_key, answer, error):
    _gemini(monkeypatch, answer)
    with pytest.raises(error):
        llm._gemini_json("s", "p", {}, 10)


@pytest.mark.parametrize("code,error", [(429, llm.LLMRateLimited), (403, llm.LLMAuthError), (400, llm.LLMError)])
def test_gemini_adapter_errors(monkeypatch, gemini_key, code, error):
    from google.genai import errors
    _gemini(monkeypatch, errors.ClientError(code, {"error": {"code": code, "message": "m", "status": "X"}}))
    with pytest.raises(error):
        llm._gemini_json("s", "p", {}, 10)


class FakeMessages:
    def __init__(self, result):
        self.result, self.kwargs = result, None

    def create(self, **kw):
        self.kwargs = kw
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _claude(monkeypatch, result):
    messages = FakeMessages(result)
    monkeypatch.setattr(llm, "_client", lambda name: SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    return messages


def _claude_answer(text, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)])


def test_claude_adapter_sends_structured_output_and_reads_json(monkeypatch, claude_key):
    messages = _claude(monkeypatch, _claude_answer('{"entities": []}'))
    assert llm._claude_json("sys", "prompt", {"type": "object"}, 100) == {"entities": []}
    kw = messages.kwargs
    assert kw["model"] == "claude-opus-5-5" and kw["system"] == "sys" and kw["max_tokens"] == 100
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert kw["fallbacks"] == "default" and "temperature" not in kw


@pytest.mark.parametrize("stop,error", [("refusal", llm.LLMRefused), ("max_tokens", llm.LLMError)])
def test_claude_adapter_stop_reasons(monkeypatch, claude_key, stop, error):
    _claude(monkeypatch, _claude_answer("{}", stop))
    with pytest.raises(error):
        llm._claude_json("s", "p", {}, 10)


@pytest.mark.parametrize("status,cls,error", [(429, "RateLimitError", llm.LLMRateLimited), (401, "AuthenticationError", llm.LLMAuthError),
                                              (403, "PermissionDeniedError", llm.LLMAuthError), (500, "InternalServerError", llm.LLMError)])
def test_claude_adapter_errors(monkeypatch, claude_key, status, cls, error):
    import anthropic
    import httpx2
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    _claude(monkeypatch, getattr(anthropic, cls)("m", response=response, body=None))
    with pytest.raises(error):
        llm._claude_json("s", "p", {}, 10)


def test_ner_batch_answers_many_texts_in_one_request(answers, gemini_key):
    texts = ["Asha lives in Pune.", "Ravi works at Wipro.", "No names here."]
    answers.queue.append({"sentences": [{"id": 1, "entities": [{"text": "Wipro", "label": "ORG"}, {"text": "Ravi", "label": "PER"}]},
                                        {"id": 0, "entities": [{"text": "Pune", "label": "LOC"}, {"text": "Asha", "label": "PER"}]},
                                        {"id": 7, "entities": [{"text": "x", "label": "PER"}]}]})
    stats = {}
    out = llm.ner_batch(texts, "en", stats=stats)
    assert [[(e["word"], e["entity_group"]) for e in o] for o in out] == [[("Asha", "PER"), ("Pune", "LOC")],
                                                                          [("Ravi", "PER"), ("Wipro", "ORG")], []]
    assert len(answers.calls) == 1 and '"id": 2' in answers.calls[0]["prompt"] and stats["unanswered"] == 1


# ── AI assistance routes ────────────────────────────────────────────────────
def test_assist_status_follows_key_and_setting(client, auth, monkeypatch):
    assert client.get("/api/llm/status", headers=auth).json() == {"available": False, "reason": "not set up"}
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    assert client.get("/api/llm/status", headers=auth).json()["reason"] == "not allowed for this account"   # default: admins only
    monkeypatch.setenv("LLM_ASSIST", "all")
    body = client.get("/api/llm/status", headers=auth).json()
    assert body["available"] and body["provider"] == "gemini" and "free tier" in body["notice"] and "test-key" not in str(body)
    monkeypatch.setenv("LLM_ASSIST", "off")
    assert not client.get("/api/llm/status", headers=auth).json()["available"]


def test_assist_entities_and_suggestions(client, auth, monkeypatch, gemini_key):
    monkeypatch.setenv("LLM_ASSIST", "all")
    seen = {}

    def fake_ner(text, lang=None, provider=None, labels=(), **k):
        seen.update(lang=lang, provider=provider, labels=list(labels))
        return [{"entity_group": "LOC", "start": 9, "end": 14, "word": "Delhi", "score": 1.0, "source": "gemini"}]
    monkeypatch.setattr(llm, "ner", fake_ner)
    monkeypatch.setattr(llm, "review", lambda text, entities, lang=None, provider=None: [{"action": "remove", "start": 0, "end": 4, "word": "Asha",
                                                                                          "label": "PER", "reason": "r", "n": len(entities)}])
    r = client.post("/api/llm/ner", json={"text": "Asha, in Delhi.", "lang": "en", "labels": ["LOC", "BOGUS"]}, headers=auth)
    assert r.status_code == 200 and r.json()["entities"][0]["word"] == "Delhi" and r.json()["model"] == "gemini-3.5-flash-lite"
    assert seen == {"lang": "en", "provider": "gemini", "labels": ["LOC"]}
    r = client.post("/api/llm/review", json={"text": "Asha, in Delhi.", "entities": [{"start": 0, "end": 4, "entity_group": "PER"}]}, headers=auth)
    assert r.status_code == 200 and r.json()["suggestions"][0]["n"] == 1


def test_assist_refusals(client, auth, monkeypatch, gemini_key):
    r = client.post("/api/llm/ner", json={"text": "Asha"}, headers=auth)
    assert r.status_code == 403                                                # default: only the owner and co-admins
    monkeypatch.setenv("LLM_ASSIST", "all")
    assert client.post("/api/llm/ner", json={"text": "x" * 4001}, headers=auth).status_code == 400
    assert client.post("/api/llm/ner", json={"text": "   "}, headers=auth).status_code == 400
    for error, code in ((llm.LLMRateLimited("q"), 429), (llm.LLMAuthError("k"), 503), (llm.LLMRefused("r"), 422), (llm.LLMError("e"), 502)):
        def boom(*a, _e=error, **k):
            raise _e
        monkeypatch.setattr(llm, "ner", boom)
        r = client.post("/api/llm/ner", json={"text": "Asha in Delhi", "lang": "en"}, headers=auth)
        assert r.status_code == code and "test-key" not in r.text
