"""Sentiment analysis: sentence splitting, the overall result, the registry, the API and saving a (corrected) result."""
import json

import pytest

import sentiment


# ── pure logic ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, pieces", [
    ("Good food. Bad service!", ["Good food.", "Bad service!"]),
    ("  One line\n\nAnother line  ", ["One line", "Another line"]),
    ("खाना अच्छा था। सेवा बुरी थी।", ["खाना अच्छा था।", "सेवा बुरी थी।"]),
    ("食物很好。服务很差！", ["食物很好。服务很差！"]),          # the frontend rule: an end mark must be followed by white space or the end
    ("Version 2.5 is out. Wow...", ["Version 2.5 is out.", "Wow..."]),
    ("...\n\n", []),
    ("", []),
])
def test_split_sentences_matches_the_frontend_rule(text, pieces):
    spans = sentiment.split_sentences(text)
    assert [s["text"] for s in spans] == pieces
    assert all(text[s["start"]:s["end"]] == s["text"] for s in spans)


def test_aggregate_is_length_weighted_and_flags_mixed_text():
    long_pos = {"start": 0, "end": 90, "probs": [0.05, 0.05, 0.9]}
    short_neg = {"start": 91, "end": 101, "probs": [0.9, 0.05, 0.05]}
    out = sentiment.aggregate([long_pos, short_neg])
    assert out["label"] == "positive" and out["mixed"] is True
    assert out["probs"] == [0.135, 0.05, 0.815]
    assert sentiment.aggregate([long_pos])["mixed"] is False
    assert sentiment.aggregate([])["label"] == "neutral"


@pytest.mark.parametrize("bad", [
    "not json", "[]", {"overall": {"label": "happy"}}, {"overall": {"label": "positive"}, "sentences": [{"label": "positive"}]},
    {"overall": {"label": "positive"}, "sentences": [{"label": "positive", "start": 5, "end": 2}]},
    {"overall": {"label": "positive"}, "sentences": "x"},
])
def test_validate_stored_refuses_bad_input(bad):
    with pytest.raises(ValueError):
        sentiment.validate_stored(json.dumps(bad) if isinstance(bad, dict) else bad)


def test_validate_stored_keeps_manual_flags_and_drops_unknown_keys():
    clean = sentiment.validate_stored({"overall": {"label": "negative", "manual": True, "evil": "<script>"},
                                       "sentences": [{"start": 0, "end": 4, "label": "neutral", "score": 0.51234567, "x": 1}], "model": "m"})
    assert clean == {"overall": {"label": "negative", "manual": True},
                     "sentences": [{"start": 0, "end": 4, "label": "neutral", "manual": False, "score": 0.5123}], "model": "m"}


def test_bundled_registry_routes_every_language_to_a_three_label_model():
    reg = sentiment.load_registry()
    entry = sentiment.model_for("xx", reg)
    assert entry["name"] in reg["models"] and len(entry["revision"]) == 40          # pinned commit
    for name, model in reg["models"].items():
        assert model["licence"].startswith(("Apache-2.0", "MIT", "CC0")), name   # open licence only (mentor rule)


def test_sentiment_model_setting_overrides_the_routes(monkeypatch):
    reg = sentiment.load_registry()
    monkeypatch.setenv("SENTIMENT_MODEL", "multi-clapai")
    assert sentiment.model_for("en", reg)["name"] == "multi-clapai"
    monkeypatch.setenv("SENTIMENT_MODEL", "D:/models/my-sentiment")
    assert sentiment.model_for("en", reg) == {"name": "D:/models/my-sentiment", "source": "D:/models/my-sentiment"}


def test_language_note_for_unmeasured_and_weak_languages():
    entry = {"measured": {"en": {"status": "beta", "score": 0.83}, "bd": {"status": "experimental", "score": 0.51}}}
    assert sentiment.language_note("en", entry) is None
    assert "experimental" in sentiment.language_note("bd", entry) and "51%" in sentiment.language_note("bd", entry)
    assert "not been measured" in sentiment.language_note("ko", entry)


def test_analyze_caches_per_sentence(monkeypatch):
    store = {}
    monkeypatch.setattr(sentiment.result_cache, "get_json", lambda k: store.get(k))
    monkeypatch.setattr(sentiment.result_cache, "put_json", lambda k, v: store.__setitem__(k, v))
    seen = []

    def classify(texts):
        seen.append(list(texts))
        return [[0.1, 0.1, 0.8] for _ in texts]
    sentiment.analyze("Great. Fine.", "en", classify=classify, model_id="m@1")
    sentiment.analyze("Fine. New one.", "en", classify=classify, model_id="m@1")
    assert seen == [["Great.", "Fine."], ["New one."]]                  # "Fine." came from the cache


# ── API ──────────────────────────────────────────────────────────────────
def test_sentiment_endpoint_gives_overall_and_sentences(client, auth):
    text = "The food was great. The service was terrible."
    body = client.post("/api/sentiment", json={"text": text, "lang": "en"}, headers=auth).json()
    assert [(text[s["start"]:s["end"]], s["label"]) for s in body["sentences"]] == [
        ("The food was great.", "positive"), ("The service was terrible.", "negative")]
    assert body["overall"]["mixed"] is True and body["lang"] == "en"
    assert "not been measured" in body.get("note", "") or "note" not in body


def test_sentiment_needs_login_and_permission(client, main_module, auth):
    assert client.post("/api/sentiment", json={"text": "x"}).status_code == 401
    import access_policy
    assert "sentiment.run" in access_policy.POLICIES["annotator"][1]
    assert "sentiment.run" not in access_policy.POLICIES["ner"][1]         # "NER only" stays NER only


def test_ner_only_account_cannot_run_sentiment(client, main_module):
    name = "neronly1"
    client.post("/api/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "password123"})
    db = main_module.SessionLocal()
    user = db.query(main_module.UserDB).filter(main_module.UserDB.username == name).one()
    user.access_policy = "ner"
    db.commit()
    db.close()
    token = client.post("/api/auth/login", json={"username": name, "password": "password123"}).json()["access_token"]
    r = client.post("/api/sentiment", json={"text": "Good."}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


def _save(client, auth, text, sent):
    r = client.post("/api/annotations", json={"original_text": text, "ner_tags": "[]", "source_lang": "en",
                                               "sentiment": json.dumps(sent) if sent is not None else None}, headers=auth)
    return r


def test_saved_sentiment_comes_back_and_is_exported(client, auth):
    text = "Good. Bad."
    result = client.post("/api/sentiment", json={"text": text, "lang": "en"}, headers=auth).json()
    result["sentences"][1]["label"], result["sentences"][1]["manual"] = "neutral", True          # a hand correction
    r = _save(client, auth, text, result)
    assert r.status_code == 201, r.text
    stored = json.loads(r.json()["sentiment"])
    assert stored["sentences"][1] == {**stored["sentences"][1], "label": "neutral", "manual": True}
    again = json.loads(client.get(f"/api/annotations/{r.json()['id']}", headers=auth).json()["sentiment"])
    assert again == stored
    exported = client.get("/api/export", headers=auth).json()
    assert exported[-1]["sentiment"]["sentences"][1]["label"] == "neutral"
    line = client.get("/api/export?format=jsonl", headers=auth).text.strip().splitlines()[-1]
    assert json.loads(line)["sentiment"]["overall"]["label"] in sentiment.LABELS


def test_save_refuses_sentences_outside_the_text(client, auth):
    bad = {"overall": {"label": "positive"}, "sentences": [{"start": 0, "end": 50, "label": "positive"}]}
    assert _save(client, auth, "Short.", bad).status_code == 400


def test_annotation_without_sentiment_still_works(client, auth):
    r = _save(client, auth, "Plain text.", None)
    assert r.status_code == 201 and r.json()["sentiment"] is None


@pytest.mark.parametrize("method", ["put", "patch"])
def test_editing_the_text_drops_a_stale_sentiment_unless_a_new_one_is_sent(client, auth, method):
    text = "Good. Bad."
    result = client.post("/api/sentiment", json={"text": text, "lang": "en"}, headers=auth).json()
    ann_id = _save(client, auth, text, result).json()["id"]
    send = getattr(client, method)
    r = send(f"/api/annotations/{ann_id}", json={"translated_text": "x"}, headers=auth)
    assert r.json()["sentiment"] is not None                                        # text unchanged: kept
    r = send(f"/api/annotations/{ann_id}", json={"original_text": "Something else entirely."}, headers=auth)
    assert r.json()["sentiment"] is None                                            # text changed: offsets are stale
    fresh = {"overall": {"label": "neutral", "manual": True}, "sentences": []}
    r = send(f"/api/annotations/{ann_id}", json={"sentiment": json.dumps(fresh)}, headers=auth)
    assert json.loads(r.json()["sentiment"])["overall"] == {"label": "neutral", "manual": True}
    r = send(f"/api/annotations/{ann_id}", json={"sentiment": ""}, headers=auth)
    assert r.json()["sentiment"] is None                                            # "" removes it


def test_health_models_names_the_sentiment_models(client):
    body = client.get("/health/models").json()
    assert body["sentiment_routes"] == {"en": "multi-clapai", "*": "multi-lxyuan"} and body["sentiment_loaded"] == []


def test_english_uses_clapai_and_every_other_language_lxyuan():
    reg = sentiment.load_registry()                       # decision 2026-12-07, from the measured results
    assert sentiment.model_for("en", reg)["name"] == "multi-clapai"
    assert {sentiment.model_for(l, reg)["name"] for l in ("hi", "bn", "mr", "ta", "fr", "zh")} == {"multi-lxyuan"}
    assert sentiment.model_for(None, reg)["name"] == "multi-lxyuan"


def test_measured_status_follows_the_documented_rule():
    for model in sentiment.load_registry()["models"].values():
        for lang, m in model["measured"].items():
            beta = m["score"] >= 0.65 and m["ci95"][0] >= 0.60 and m["texts"] >= 150
            assert m["status"] == ("beta" if beta else "experimental"), lang


def test_language_note_uses_the_model_of_that_language():
    reg = sentiment.load_registry()
    assert sentiment.language_note("en", sentiment.model_for("en", reg)) is None              # beta: no warning
    assert "experimental" in sentiment.language_note("or", sentiment.model_for("or", reg))    # Odia is at chance level
    assert "not been measured" in sentiment.language_note("ja", sentiment.model_for("ja", reg))
