"""The translation engine picker: a chosen engine is tried first, the others stay as fallback, and who may choose Gemini / Claude
follows LLM_ASSIST (same rule as AI assistance). No real engine is called: `providers` replaces them with labelled stand-ins."""
import uuid

import pytest

import llm_provider as llm
from test_api import upload, wait_for

ADMIN_PASSWORD = "admin-pass-123"


@pytest.fixture
def gemini(main_module, monkeypatch):
    """A Gemini key is set and Gemini 'translates' with a GEM: prefix."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    calls = []
    monkeypatch.setattr(llm, "translate", lambda src, tgt, text, provider=None: calls.append(provider) or "GEM:" + text)
    return calls


@pytest.fixture
def admin_auth(client, main_module, monkeypatch):
    name = "boss" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("ADMIN_USERNAME", name)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("ADMIN_EMAIL", f"{name}@example.com")
    main_module.seed_admin_from_env()
    token = client.post("/api/auth/login", json={"username": name, "password": ADMIN_PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def names(client, headers):
    r = client.get("/api/translation-engines", headers=headers)
    assert r.status_code == 200, r.text
    return [e["name"] for e in r.json()["engines"]]


# ── order ────────────────────────────────────────────────────────────────
def test_a_chosen_engine_goes_first_and_the_rest_stay_as_fallback(main_module, monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "azure,local")
    assert main_module._provider_order() == ["azure", "local"]
    assert main_module._provider_order("local") == ["local", "azure"]
    assert main_module._provider_order("gemini") == ["gemini", "azure", "local"]       # need not be listed in TRANSLATION_PROVIDERS
    assert main_module._provider_order("bogus") == ["azure", "local"]


def test_a_repeated_name_in_the_setting_is_tried_once(main_module, monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "local,azure,local")
    assert main_module._provider_order() == ["local", "azure"]


# ── what the picker offers ──────────────────────────────────────────────
def test_picker_lists_only_engines_that_are_set_up(client, auth, providers):
    body = client.get("/api/translation-engines", headers=auth).json()
    assert [e["name"] for e in body["engines"]] == ["local"]                # no Azure key, no LLM key, google/mymemory not listed
    assert body["automatic"] == ["Local open-source models (offline)"]
    assert body["engines"][0]["notice"] is None


def test_picker_offers_azure_when_its_key_is_set(client, auth, providers, azure_on):
    assert names(client, auth) == ["azure", "local"]


def test_google_and_mymemory_are_offered_only_when_the_admin_listed_them(client, auth, providers, monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDERS", "local,mymemory")
    assert names(client, auth) == ["local", "mymemory"]


def test_gemini_is_offered_to_admins_by_default_and_not_to_users(client, auth, admin_auth, providers, gemini):
    assert "gemini" not in names(client, auth)                               # LLM_ASSIST default: admins
    body = client.get("/api/translation-engines", headers=admin_auth).json()
    gem = next(e for e in body["engines"] if e["name"] == "gemini")
    assert gem["label"] == "Google Gemini (LLM)" and "free tier" in gem["notice"]
    assert "test-key-not-real" not in str(body)


@pytest.mark.parametrize("mode,offered", [("all", True), ("off", False), ("admins", False), ("nonsense", False)])
def test_llm_assist_decides_who_may_choose_gemini(client, auth, providers, gemini, monkeypatch, mode, offered):
    monkeypatch.setenv("LLM_ASSIST", mode)
    assert ("gemini" in names(client, auth)) is offered


def test_picker_needs_the_translate_permission(client):
    assert client.get("/api/translation-engines").status_code in (401, 403)


# ── typed text ──────────────────────────────────────────────────────────
def test_typed_text_uses_the_chosen_engine(client, auth, providers, azure_on):
    r = client.post("/api/translate", json={"text": "Hello world.", "source_lang": "en", "target_lang": "hi", "engine": "local"}, headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["translated_text"] == "LOC:Hello world." and body["provider"] == "Local open-source models (offline)"
    assert body["engine"] == "local" and body["fallback_note"] is None and not providers["azure"]


@pytest.mark.parametrize("engine", [None, "auto", "AUTO", ""])
def test_automatic_keeps_the_server_order(client, auth, providers, azure_on, engine):
    r = client.post("/api/translate", json={"text": "Hello.", "source_lang": "en", "target_lang": "hi", "engine": engine}, headers=auth)
    assert r.json()["translated_text"] == "AZ:Hello." and r.json()["engine"] == "auto"


def test_gemini_chosen_by_an_admin(client, admin_auth, providers, gemini, azure_on):
    r = client.post("/api/translate", json={"text": "Hello.", "source_lang": "en", "target_lang": "hi", "engine": "gemini"}, headers=admin_auth)
    assert r.status_code == 200, r.text
    assert r.json()["translated_text"] == "GEM:Hello." and r.json()["provider"] == "Google Gemini (LLM)"
    assert gemini == ["gemini"] and not providers["azure"]


def test_a_user_may_not_choose_gemini_and_is_not_charged(client, auth, providers, gemini, main_module, monkeypatch):
    charged = []
    monkeypatch.setattr(main_module, "_reserve_usage", lambda *a, **k: charged.append(a) or False)
    r = client.post("/api/translate", json={"text": "Hello.", "source_lang": "en", "target_lang": "hi", "engine": "gemini"}, headers=auth)
    assert r.status_code == 403 and "Automatic" in r.json()["detail"] and gemini == [] and charged == []


@pytest.mark.parametrize("engine", ["claude", "deepl", "azure"])
def test_an_engine_that_is_not_set_up_is_refused(client, auth, providers, engine):
    r = client.post("/api/translate", json={"text": "Hello.", "source_lang": "en", "target_lang": "hi", "engine": engine}, headers=auth)
    assert r.status_code == 400 and "not set up" in r.json()["detail"] and not providers["local"]


def test_when_the_chosen_engine_fails_the_next_one_translates_and_the_note_says_so(client, admin_auth, providers, gemini, monkeypatch):
    def busy(*a, **k):
        raise llm.LLMRateLimited("quota")
    monkeypatch.setattr(llm, "translate", busy)
    r = client.post("/api/translate", json={"text": "Hello.", "source_lang": "en", "target_lang": "hi", "engine": "gemini"}, headers=admin_auth)
    body = r.json()
    assert r.status_code == 200 and body["translated_text"] == "LOC:Hello." and body["provider"] == "Local open-source models (offline)"
    assert body["fallback_note"].startswith("Google Gemini (LLM) could not translate this text")


def test_fallback_note_wording(main_module):
    note = main_module._fallback_note
    assert note(None, ["azure"]) is None and note("azure", ["azure"]) is None and note("azure", []) is None
    assert "could not translate this text" in note("gemini", ["local"])
    assert "did the rest" in note("gemini", ["gemini", "local"])


def test_a_chosen_result_is_cached_apart_from_the_automatic_one(client, admin_auth, providers, gemini, azure_on):
    payload = {"text": "Good morning.", "source_lang": "en", "target_lang": "hi"}
    assert client.post("/api/translate", json=payload, headers=admin_auth).json()["translated_text"] == "AZ:Good morning."
    r = client.post("/api/translate", json={**payload, "engine": "gemini"}, headers=admin_auth)
    assert r.json()["translated_text"] == "GEM:Good morning."


# ── documents ───────────────────────────────────────────────────────────
def test_a_document_job_uses_and_keeps_the_chosen_engine(client, auth, providers, azure_on, main_module):
    doc = upload(client, auth).json()
    r = client.post(f"/api/documents/{doc['doc_id']}/analyze", json={"source_lang": "en", "target_lang": "hi", "engine": "local"}, headers=auth)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    res = wait_for(client, auth, job_id)["result"]
    assert res["translation_engines"] == ["Local open-source models (offline)"] and res["translated_preview"].startswith("LOC:")
    assert res["translation_fallback_note"] is None and not providers["azure"]
    db = main_module.SessionLocal()
    try:
        assert db.get(main_module.JobDB, job_id).engine == "local"                # saved, so a restarted job keeps the choice
    finally:
        db.close()


def test_a_document_job_refuses_an_engine_the_user_may_not_choose(client, auth, providers, gemini):
    doc = upload(client, auth).json()
    r = client.post(f"/api/documents/{doc['doc_id']}/analyze", json={"source_lang": "en", "target_lang": "hi", "engine": "gemini"}, headers=auth)
    assert r.status_code == 403
    assert client.get("/api/jobs", headers=auth).json() == {"jobs": []}


def test_entities_only_ignores_the_engine(client, auth, providers):
    doc = upload(client, auth).json()
    r = client.post(f"/api/documents/{doc['doc_id']}/analyze", json={"mode": "ner", "engine": "claude"}, headers=auth)
    assert r.status_code == 202
    assert wait_for(client, auth, r.json()["job_id"])["status"] == "done"
