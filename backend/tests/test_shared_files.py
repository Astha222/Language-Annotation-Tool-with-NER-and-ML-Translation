"""Step 3: the admin's file library and sharing. Access needs the account AND an active share; groups give nothing by themselves."""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from test_access_policies import _change, _headers, _log, admin, give, new_account, rented  # noqa: F401  (shared fixtures)
from test_api import wait_for

TEXT = ("Alice met Bob in Paris. " * 400).strip()           # 9,599 characters: two pages of 5,000 (reading a file trims the end)


def _api(client, who, method, path, expected=200, **kw):
    r = client.request(method, path, headers=who.headers, **kw)
    assert r.status_code == expected, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def _upload(client, admin, name="report.txt", content=TEXT.encode(), expected=201, **form):
    return _api(client, admin, "POST", "/api/admin/files", expected, files={"file": (name, content, "text/plain")}, data=form)


def _share(client, admin, file_id, expected=201, **body):
    """Preview, then send with the preview's fingerprint."""
    plan = _api(client, admin, "POST", f"/api/admin/files/{file_id}/share/preview", json=body)
    out = _api(client, admin, "POST", f"/api/admin/files/{file_id}/share", expected, json={**body, "fingerprint": plan["fingerprint"]})
    return plan, out


def _mine(client, who):
    return {f["id"]: f for f in _api(client, who, "GET", "/api/shared/files")["files"]}


@pytest.fixture
def reader(new_account, give):
    """An account that may see shared items, and analyse and download them."""
    def make(policy="annotator", extras=("shared.view", "files.download")):
        return give(new_account(), policy, list(extras))
    return make


@pytest.fixture
def stored(client, admin):
    return _upload(client, admin, title="  Quarterly   report ", description="for the team")


@pytest.fixture
def group(client, admin):
    def make(*accounts):
        gid = _api(client, admin, "POST", "/api/admin/groups", 201, json={"name": f"G{time.time_ns()}"})["id"]
        if accounts:
            _api(client, admin, "POST", f"/api/admin/groups/{gid}/members", json={"user_ids": [a.id for a in accounts]})
        return gid
    return make


# ── the library ─────────────────────────────────────────────────────────────
def test_upload_keeps_the_original_and_its_text_outside_the_web_folders(client, main_module, admin, stored):
    assert (stored["title"], stored["description"], stored["original_name"], stored["chars"], stored["has_text"]) == (
        "Quarterly report", "for the team", "report.txt", len(TEXT), True)
    row = main_module.SessionLocal().get(main_module.SharedFileDB, stored["id"])
    original, text = main_module._file_paths(row)
    assert original.read_bytes() == TEXT.encode() and text.read_text(encoding="utf-8") == TEXT
    assert original.parent == main_module.FILE_DIR and "report" not in original.name                    # random name on disk
    listing = _api(client, admin, "GET", "/api/admin/files")                    # the test database is shared: other tests' files are there too
    assert listing["stored_bytes"] >= 2 * len(TEXT) and listing["limit_bytes"] == 5 * 1024 ** 3
    assert next(f for f in listing["files"] if f["id"] == stored["id"])["recipients"] == 0
    assert stored["id"] in [f["id"] for f in _api(client, admin, "GET", "/api/admin/files?search=QUARTER")["files"]]
    assert _api(client, admin, "GET", "/api/admin/files?search=nothing-matches-this")["files"] == []


@pytest.mark.parametrize("name, content, code", [("empty.txt", b"", 400), ("program.exe", b"MZ", 400), ("old.doc", b"x", 400)])
def test_bad_uploads_leave_nothing_behind(client, main_module, admin, name, content, code):
    before = len(_api(client, admin, "GET", "/api/admin/files")["files"])
    _upload(client, admin, name, content, expected=code)
    assert list(main_module.FILE_DIR.iterdir()) == [] and len(_api(client, admin, "GET", "/api/admin/files")["files"]) == before


def test_a_file_without_readable_text_can_only_be_downloaded(client, admin, reader):
    f = _upload(client, admin, "scan.pdf", b"%PDF-1.4 not really a pdf")
    assert f["has_text"] is False and f["chars"] == 0
    account = reader()
    _share(client, admin, f["id"], user_ids=[account.id], can_analyze=True, can_download=True)
    listed = _mine(client, account)[f["id"]]
    assert listed["can_analyze"] is False and listed["can_download"] is True
    assert "No text" in _api(client, account, "GET", f"/api/shared/files/{f['id']}/text", 400)["detail"]
    assert _api(client, account, "POST", f"/api/shared/files/{f['id']}/analyze", 400, json={"mode": "ner"})
    assert client.get(f"/api/shared/files/{f['id']}/download", headers=account.headers).content == b"%PDF-1.4 not really a pdf"


def test_the_storage_limit_is_kept(client, main_module, monkeypatch, admin):
    listing = _api(client, admin, "GET", "/api/admin/files")
    monkeypatch.setenv("SHARED_FILES_MAX_GB", str((listing["stored_bytes"] + 3 * len(TEXT)) / 1024 ** 3))     # room for one more file, not two
    _upload(client, admin)
    r = _upload(client, admin, expected=413)
    assert "storage limit" in r["detail"] and len(_api(client, admin, "GET", "/api/admin/files")["files"]) == len(listing["files"]) + 1
    assert len(list(main_module.FILE_DIR.iterdir())) == 2                                                 # only the first file's two parts


def test_files_that_are_too_large_are_refused_before_they_are_stored(client, main_module, monkeypatch, admin):
    monkeypatch.setattr(main_module, "MAX_UPLOAD_BYTES", 1000)
    _upload(client, admin, content=b"x" * 1001, expected=413)
    assert list(main_module.FILE_DIR.iterdir()) == []


def test_unfinished_uploads_are_cleaned_but_unknown_files_are_kept(main_module, admin, stored):
    d = main_module.FILE_DIR
    old, new, unknown = d / "a.upload.txt", d / "b.txt.part", d / "c0ffee.bin"
    for p in (old, new, unknown):
        p.write_text("x")
    import os
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    assert main_module.clean_file_dir() == {"removed": 1, "unknown": 1}
    assert not old.exists() and new.exists() and unknown.exists() and len(list(d.glob("*.bin"))) == 2


def test_only_the_admin_manages_the_library(client, stored, reader):
    account = reader()
    for method, path in (("GET", "/api/admin/files"), ("GET", f"/api/admin/files/{stored['id']}"), ("DELETE", f"/api/admin/files/{stored['id']}"),
                         ("GET", f"/api/admin/files/{stored['id']}/download"), ("POST", f"/api/admin/files/{stored['id']}/share/preview")):
        assert client.request(method, path, json={"all_users": True}, headers=account.headers).status_code == 403, path


# ── who may see a shared file ───────────────────────────────────────────────
def test_access_needs_both_the_account_and_a_share(client, admin, stored, new_account, give):
    account = give(new_account(), "annotator")                                                          # no "shared items" yet
    plan = _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share/preview", json={"user_ids": [account.id]})
    assert plan["recipients"] == [] and plan["excluded"][0]["reason"] == "No permission to see shared items"
    assert client.get("/api/shared/files", headers=account.headers).status_code == 403
    give(account, "annotator", ["shared.view"])
    assert _mine(client, account) == {}                                                                  # permission, but no share
    _share(client, admin, stored["id"], user_ids=[account.id])
    assert list(_mine(client, account)) == [stored["id"]]
    give(account, "annotator")                                                                           # the account loses it: no access
    assert client.get(f"/api/shared/files/{stored['id']}/text", headers=account.headers).status_code == 403


def test_the_default_share_is_view_only(client, admin, stored, reader):
    account = reader()
    _share(client, admin, stored["id"], user_ids=[account.id])
    listed = _mine(client, account)[stored["id"]]
    assert (listed["can_analyze"], listed["can_download"]) == (False, False)
    page = _api(client, account, "GET", f"/api/shared/files/{stored['id']}/text")
    assert (page["page"], page["pages"], page["text"]) == (1, 2, TEXT[:5000])
    assert _api(client, account, "GET", f"/api/shared/files/{stored['id']}/text?page=99")["text"] == TEXT[5000:]
    assert client.get(f"/api/shared/files/{stored['id']}/download", headers=account.headers).status_code == 403
    assert client.post(f"/api/shared/files/{stored['id']}/analyze", json={"mode": "ner"}, headers=account.headers).status_code == 403


def test_nobody_can_reach_files_that_were_not_shared_with_them(client, admin, stored, reader):
    owner, other = reader(), reader()
    _share(client, admin, stored["id"], user_ids=[owner.id], can_download=True, can_analyze=True)
    for path in ("text", "download"):
        assert client.get(f"/api/shared/files/{stored['id']}/{path}", headers=other.headers).status_code == 404     # does not exist for them
        assert client.get(f"/api/shared/files/999999/{path}", headers=owner.headers).status_code == 404
    assert client.post(f"/api/shared/files/{stored['id']}/analyze", json={"mode": "ner"}, headers=other.headers).status_code == 404
    assert "recipients" not in repr(_api(client, owner, "GET", "/api/shared/files")) and other.name not in repr(_mine(client, owner))


def test_downloads_are_saved_never_opened(client, admin, reader):
    f = _upload(client, admin, "page.html", b"<script>alert(1)</script>")
    account = reader()
    _share(client, admin, f["id"], user_ids=[account.id], can_download=True)
    r = client.get(f"/api/shared/files/{f['id']}/download", headers=account.headers)
    assert r.status_code == 200 and r.content == b"<script>alert(1)</script>"
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment") and "no-store" in r.headers["cache-control"]


def test_download_needs_the_account_permission_too(client, admin, stored, reader):
    account = reader(extras=("shared.view",))
    plan, _ = _share(client, admin, stored["id"], user_ids=[account.id], can_download=True)
    assert plan["limited"][0]["reason"].startswith("cannot download")
    assert _mine(client, account)[stored["id"]]["can_download"] is False
    assert client.get(f"/api/shared/files/{stored['id']}/download", headers=account.headers).status_code == 403


def test_a_viewer_can_be_given_downloads(client, admin, stored, new_account, give):
    account = give(new_account(), "viewer", ["files.download"])
    _share(client, admin, stored["id"], user_ids=[account.id], can_download=True, can_analyze=True)
    listed = _mine(client, account)[stored["id"]]
    assert listed["can_download"] is True and listed["can_analyze"] is False


def test_several_shares_add_up_and_one_ending_keeps_the_others(client, admin, stored, reader):
    account = reader()
    _, first = _share(client, admin, stored["id"], user_ids=[account.id])
    _, second = _share(client, admin, stored["id"], user_ids=[account.id], can_download=True)
    assert _mine(client, account)[stored["id"]]["can_download"] is True
    _api(client, admin, "POST", f"/api/admin/file-shares/{second['share_id']}/revoke")
    assert _mine(client, account)[stored["id"]]["can_download"] is False                               # the first share still allows viewing
    _api(client, admin, "POST", f"/api/admin/file-shares/{first['share_id']}/revoke")
    assert _mine(client, account) == {}


def test_a_share_ends_after_its_last_day(client, main_module, admin, stored, reader):
    account = reader()
    plan, out = _share(client, admin, stored["id"], user_ids=[account.id], expires_on=(datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat())
    assert plan["expires_at"].endswith("18:30:00.000000+00:00")                                           # midnight in India after the last day
    assert _mine(client, account)[stored["id"]]["expires_at"] == plan["expires_at"]
    db = main_module.SessionLocal()
    db.get(main_module.FileShareDB, out["share_id"]).expires_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="microseconds")
    db.commit()
    db.close()
    assert _mine(client, account) == {}
    for bad in ("2020-01-01", "31-12-2026", (datetime.now(timezone.utc) + timedelta(days=4000)).date().isoformat()):
        _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share/preview", 400, json={"user_ids": [account.id], "expires_on": bad})


# ── choosing recipients ─────────────────────────────────────────────────────
def test_one_person_in_several_places_gets_the_file_once(client, admin, stored, reader, group):
    account, other = reader(), reader()
    g1, g2 = group(account), group(account, other)
    plan, out = _share(client, admin, stored["id"], user_ids=[account.id, account.id], group_ids=[g1, g2])
    assert {r["username"]: len(r["via"]) for r in plan["recipients"]} == {account.name: 3, other.name: 1} and out["recipients"] == 2
    details = _api(client, admin, "GET", f"/api/admin/files/{stored['id']}")
    assert [s["recipient_count"] for s in details["shares"]] == [2]
    assert next(r for r in details["recipients"] if r["id"] == account.id)["via"][0] == "chosen"


def test_all_users_means_the_eligible_users_of_now(client, admin, stored, reader, new_account):
    first, waiting = reader(), new_account()
    plan, _ = _share(client, admin, stored["id"], all_users=True)
    names = {r["username"] for r in plan["recipients"]}
    assert first.name in names and admin.name not in names and waiting.name not in names
    assert {"id": waiting.id, "username": waiting.name, "reason": "Waiting for approval"} in plan["excluded"]
    later = reader()
    assert _mine(client, later) == {} and stored["id"] in _mine(client, first)                            # who joins later gets nothing


def test_the_admin_cannot_be_a_recipient(client, admin, stored, reader):
    uid = admin.me["id"]
    plan = _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share/preview", json={"user_ids": [uid]})
    assert plan["recipients"] == [] and plan["excluded"][0]["reason"] == "The admin sees every file."
    _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share", 400, json={"user_ids": [uid], "fingerprint": plan["fingerprint"]})


def test_sending_checks_that_nothing_changed_since_the_preview(client, admin, stored, reader, group):
    account, joiner = reader(), reader()
    gid = group(account)
    plan = _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share/preview", json={"group_ids": [gid]})
    _api(client, admin, "POST", f"/api/admin/groups/{gid}/members", json={"user_ids": [joiner.id]})
    r = _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share", 409, json={"group_ids": [gid], "fingerprint": plan["fingerprint"]})
    assert "preview" in r["detail"] and _mine(client, joiner) == {}
    for changed in ({"can_download": True}, {"expires_on": datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()}):    # also the rights and the date
        _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share", 409, json={"group_ids": [gid], "fingerprint": plan["fingerprint"], **changed})
    for bad in ({}, {"user_ids": [99999999]}, {"group_ids": [99999999]}):
        _api(client, admin, "POST", f"/api/admin/files/{stored['id']}/share/preview", 400, json=bad)


def test_leaving_a_group_ends_only_what_came_from_that_group(client, admin, stored, reader, group):
    account = reader()
    g1, g2 = group(account), group(account)
    _share(client, admin, stored["id"], group_ids=[g1], can_download=True)
    _share(client, admin, stored["id"], group_ids=[g2])
    _api(client, admin, "DELETE", f"/api/admin/groups/{g1}/members/{account.id}")
    assert _mine(client, account)[stored["id"]]["can_download"] is False                               # g2's view-only share stays
    _api(client, admin, "POST", f"/api/admin/groups/{g1}/members", json={"user_ids": [account.id]})
    assert _mine(client, account)[stored["id"]]["can_download"] is False                               # joining again brings nothing back
    _api(client, admin, "DELETE", f"/api/admin/groups/{g2}")
    assert _mine(client, account) == {}


def test_a_direct_share_survives_the_group_ending(client, admin, stored, reader, group):
    account = reader()
    gid = group(account)
    _share(client, admin, stored["id"], user_ids=[account.id], group_ids=[gid])
    _api(client, admin, "DELETE", f"/api/admin/groups/{gid}")
    assert stored["id"] in _mine(client, account)


def test_the_admin_can_remove_one_persons_access_completely(client, main_module, admin, stored, reader, group):
    account, other = reader(), reader()
    _share(client, admin, stored["id"], user_ids=[account.id], group_ids=[group(account, other)], all_users=True)
    _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}/recipients/{account.id}")
    assert _mine(client, account) == {} and stored["id"] in _mine(client, other)
    _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}/recipients/{account.id}", 404)
    assert [r["details"] for r in _log(main_module, username=account.name) if r["action"] == "admin.file_unshare"] == [
        "all shares of this file ended for this user"]


def test_deleting_a_file_ends_every_share_and_removes_it_from_disk(client, main_module, admin, stored, reader):
    account = reader()
    _share(client, admin, stored["id"], user_ids=[account.id])
    out = _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}")
    assert out["users_lost_access"] == 1 and _mine(client, account) == {} and list(main_module.FILE_DIR.iterdir()) == []
    _api(client, admin, "GET", f"/api/admin/files/{stored['id']}", 404)


def test_deleting_an_account_ends_its_shares(client, admin, stored, reader):
    account = reader()
    _share(client, admin, stored["id"], user_ids=[account.id])
    _api(client, admin, "DELETE", f"/api/admin/users/{account.id}", params={"confirm_username": account.name})
    assert _api(client, admin, "GET", f"/api/admin/files/{stored['id']}")["recipients"] == []


# ── analysing a shared file ─────────────────────────────────────────────────
def test_analysis_counts_as_usage_and_the_result_stays_in_the_users_history(client, providers, admin, rented, give, stored):
    account = rented(analyses=5, extras=("shared.view",))
    _, out = _share(client, admin, stored["id"], user_ids=[account.id], can_analyze=True)
    r = _api(client, account, "POST", f"/api/shared/files/{stored['id']}/analyze", 202, json={"mode": "both", "target_lang": "fr", "source_lang": "en"})
    job = wait_for(client, account.headers, r["job_id"])
    assert job["status"] == "done" and account.me["rent_used_analyses"] == 2
    saved = _api(client, account, "GET", f"/api/annotations/{job['result']['annotation_id']}")
    assert saved["original_text"] == TEXT and saved["source_name"] == "report.txt"
    _api(client, admin, "POST", f"/api/admin/file-shares/{out['share_id']}/revoke")
    assert _api(client, account, "GET", f"/api/annotations/{job['result']['annotation_id']}")["original_text"] == TEXT


def test_analysis_needs_no_upload_permission_but_does_need_the_share(client, providers, admin, stored, new_account, give):
    account = give(new_account(), "ner", ["shared.view"])                                              # no "documents.upload"
    _share(client, admin, stored["id"], user_ids=[account.id], can_analyze=True)
    r = _api(client, account, "POST", f"/api/shared/files/{stored['id']}/analyze", 202, json={"mode": "ner"})
    assert wait_for(client, account.headers, r["job_id"])["status"] == "done"
    assert client.post(f"/api/shared/files/{stored['id']}/analyze", json={"mode": "translate"}, headers=account.headers).status_code == 403


@pytest.mark.parametrize("how", ["revoke share", "remove person", "leave group", "delete file"])
def test_a_running_analysis_stops_when_the_admin_takes_the_file_away(client, main_module, monkeypatch, providers, admin, stored, reader, group, how):
    m, account = main_module, reader()
    gid = group(account)
    _, out = _share(client, admin, stored["id"], group_ids=[gid], can_analyze=True)
    started, release = threading.Event(), threading.Event()

    def slow(text, lang, progress=None, cancelled=None, **kwargs):
        started.set()
        release.wait(10)
        if cancelled and cancelled():
            raise m.JobCancelled()
        return []
    monkeypatch.setattr(m, "run_ner", slow)
    job_id = _api(client, account, "POST", f"/api/shared/files/{stored['id']}/analyze", 202, json={"mode": "ner"})["job_id"]
    assert started.wait(10)
    {"revoke share": lambda: _api(client, admin, "POST", f"/api/admin/file-shares/{out['share_id']}/revoke"),
     "remove person": lambda: _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}/recipients/{account.id}"),
     "leave group": lambda: _api(client, admin, "DELETE", f"/api/admin/groups/{gid}/members/{account.id}"),
     "delete file": lambda: _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}")}[how]()
    release.set()
    deadline = time.time() + 10
    while m.JOBS[job_id]["status"] in m.ACTIVE_JOB_STATES and time.time() < deadline:
        time.sleep(0.05)
    assert m.JOBS[job_id]["status"] == "cancelled"


def test_a_job_on_a_shared_file_does_not_restart_after_access_ended(client, main_module, providers, admin, stored, reader):
    m, account = main_module, reader()
    _, out = _share(client, admin, stored["id"], user_ids=[account.id], can_analyze=True)
    job_id = _api(client, account, "POST", f"/api/shared/files/{stored['id']}/analyze", 202, json={"mode": "ner"})["job_id"]
    wait_for(client, account.headers, job_id)
    db = m.SessionLocal()
    row = db.get(m.JobDB, job_id)
    assert row.shared_file_id == stored["id"]
    row.status, row.result = "running", None
    db.commit()
    db.close()
    m.JOBS.clear()
    _api(client, admin, "POST", f"/api/admin/file-shares/{out['share_id']}/revoke")
    m.recover_jobs()
    deadline = time.time() + 10
    while m.JOBS[job_id]["status"] in m.ACTIVE_JOB_STATES and time.time() < deadline:
        time.sleep(0.05)
    assert m.JOBS[job_id]["status"] == "error" and "no longer analyse" in m.JOBS[job_id]["error"]


# ── logs ────────────────────────────────────────────────────────────────────
def test_the_log_never_contains_the_file_name_or_its_text(client, main_module, providers, admin, reader):
    secret = "Zanzibarsecret"
    f = _upload(client, admin, f"{secret}.txt", f"{secret} met Bob.".encode(), title=f"{secret} title")
    account = reader()
    _share(client, admin, f["id"], user_ids=[account.id], can_analyze=True, can_download=True)
    client.get(f"/api/shared/files/{f['id']}/text", headers=account.headers)
    client.get(f"/api/shared/files/{f['id']}/download", headers=account.headers)
    job = _api(client, account, "POST", f"/api/shared/files/{f['id']}/analyze", 202, json={"mode": "ner"})["job_id"]
    wait_for(client, account.headers, job)
    rows = _log(main_module, username=account.name) + _log(main_module, username=admin.name)
    assert {"shared.view", "shared.download", "shared.analyze", "admin.file_share", "admin.file_upload"} <= {r["action"] for r in rows}
    assert secret not in repr(rows)


def test_a_step_2_database_gets_the_new_tables_and_column(main_module, monkeypatch, tmp_path):
    import sqlite3
    from sqlalchemy import create_engine
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE jobs (id VARCHAR(32) PRIMARY KEY, mode VARCHAR(16))")
    con.commit()
    con.close()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(main_module, "engine", engine)
    main_module.Base.metadata.create_all(bind=engine)
    for _ in range(2):
        main_module._migrate_table("jobs", main_module._JOB_COLUMN_MIGRATIONS)
    engine.dispose()
    con = sqlite3.connect(path)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    columns = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
    con.close()
    assert {"shared_files", "file_shares", "file_share_recipients"} <= tables and "shared_file_id" in columns
