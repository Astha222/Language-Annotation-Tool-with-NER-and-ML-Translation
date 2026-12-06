"""Step 5: the admin shares a copy of saved work (or approved task work) as a read-only example."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import access_policy
from test_access_policies import _log, admin, give, new_account, rented  # noqa: F401  (shared fixtures)
from test_shared_files import _api
from test_tasks import _assign, _mine

TEXT = "Alice met Bob in Paris. " * 300                    # 7,200 characters: two pages
TAGS = [{"word": "Alice", "entity_group": "PER", "score": 0.99, "start": i * 24, "end": i * 24 + 5} for i in range(120)]


@pytest.fixture
def viewer(new_account, give):
    def make(policy="annotator", extras=("shared.view",)):
        return give(new_account(), policy, list(extras))
    return make


@pytest.fixture
def saved(client, viewer):
    """Saved work of an ordinary user."""
    author = viewer("annotator", ())
    r = client.post("/api/annotations", headers=author.headers, json={"original_text": TEXT, "translated_text": "T" * 6000,
                                                                       "ner_tags": json.dumps(TAGS), "source_lang": "en", "target_lang": "hi"})
    assert r.status_code == 201, r.text
    return author, r.json()["id"]


@pytest.fixture
def item(client, admin, saved):
    def make(**body):
        return _api(client, admin, "POST", "/api/admin/shared-annotations", 201, json={"annotation_id": saved[1], "title": "Good example", **body})
    return make


def _share(client, admin, item_id, expected=201, **body):
    plan = _api(client, admin, "POST", f"/api/admin/shared-annotations/{item_id}/share/preview", json=body)
    out = _api(client, admin, "POST", f"/api/admin/shared-annotations/{item_id}/share", expected, json={**body, "fingerprint": plan["fingerprint"]})
    return plan, out


def _mine_items(client, who):
    return {i["id"]: i for i in _api(client, who, "GET", "/api/shared/annotations")["items"]}


def test_the_permission_is_now_for_all_shared_items():
    assert access_policy.PERMISSIONS["shared.view"] == "See items shared by the admin"
    with pytest.raises(ValueError, match="See items shared by the admin"):
        access_policy.validate("ner", ["files.download"])


def test_a_copy_is_taken_and_logged_on_the_authors_account(client, main_module, admin, saved, item):
    author, ann_id = saved
    it = item(note=" read this ")
    assert (it["title"], it["note"], it["chars"], it["entity_count"], it["author"], it["show_author"], it["source"]) == (
        "Good example", "read this", len(TEXT), 120, author.name, False, f"saved work #{ann_id}")
    client.patch(f"/api/annotations/{ann_id}", headers=author.headers, json={"original_text": "changed later"})
    client.delete(f"/api/annotations/{ann_id}", headers=author.headers)
    db = main_module.SessionLocal()
    assert db.get(main_module.SharedAnnotationDB, it["id"]).original_text == TEXT            # the copy does not change
    db.close()
    assert _log(main_module, user_id=author.id, action="admin.annotation_snapshot")
    for bad in ({}, {"annotation_id": ann_id, "task_assignment_id": 1}, {"annotation_id": 99999999}, {"annotation_id": 1, "title": "x" * 121}):
        assert client.post("/api/admin/shared-annotations", json=bad, headers=admin.headers).status_code in (400, 404)


def test_nothing_is_copied_when_the_log_fails(client, main_module, admin, saved, monkeypatch):
    monkeypatch.setattr(main_module, "_log_activity", lambda *a, **k: False)
    before = len(_api(client, admin, "GET", "/api/admin/shared-annotations")["items"])
    _api(client, admin, "POST", "/api/admin/shared-annotations", 503, json={"annotation_id": saved[1]})
    assert len(_api(client, admin, "GET", "/api/admin/shared-annotations")["items"]) == before


def test_users_see_it_in_pages_without_the_author_unless_the_admin_chooses(client, main_module, admin, saved, item, viewer):
    reader = viewer()
    it = item()
    _share(client, admin, it["id"], user_ids=[reader.id])
    listed = _mine_items(client, reader)[it["id"]]
    assert listed["author"] is None and listed["can_copy"] is False and listed["copied"] is False
    page = _api(client, reader, "GET", f"/api/shared/annotations/{it['id']}")
    assert (page["pages"], page["tpages"], page["epages"], len(page["entities"])) == (2, 2, 3, 50) and page["text"] == TEXT[:5000]
    assert _api(client, reader, "GET", f"/api/shared/annotations/{it['id']}?page=2&tpage=2&epage=3")["entities"][-1]["start"] == 119 * 24
    assert len(_log(main_module, user_id=reader.id, action="shared.annotation_view")) == 1        # once per opening, not per page
    _api(client, admin, "PATCH", f"/api/admin/shared-annotations/{it['id']}", json={"show_author": True})
    assert _mine_items(client, reader)[it["id"]]["author"] == saved[0].name


def test_the_preview_says_who_cannot_get_it_and_who_can_only_view(client, admin, item, viewer, new_account):
    ok, no_save, no_shared, waiting = viewer(), viewer("viewer", ()), viewer("ner", ()), new_account()
    it = item()
    plan = _api(client, admin, "POST", f"/api/admin/shared-annotations/{it['id']}/share/preview",
                json={"user_ids": [ok.id, no_save.id, no_shared.id, waiting.id], "can_copy": True})
    assert sorted(r["username"] for r in plan["recipients"]) == sorted([ok.name, no_save.name])
    assert {e["username"]: e["reason"] for e in plan["excluded"]} == {no_shared.name: "No permission to see shared items", waiting.name: "Waiting for approval"}
    assert [x["username"] for x in plan["limited"]] == [no_save.name]
    me = _api(client, admin, "GET", "/api/auth/me")
    assert _api(client, admin, "POST", f"/api/admin/shared-annotations/{it['id']}/share/preview", json={"user_ids": [me["id"]]})["excluded"][0]["reason"] \
        == "The admin sees everything shared."


def test_copy_into_the_history_once_and_only_when_allowed(client, main_module, admin, item, viewer, rented):
    reader, viewer_only = viewer(), viewer("viewer", ())
    renter = rented(analyses=1, policy="annotator", extras=("shared.view",))
    it = item()
    _share(client, admin, it["id"], user_ids=[reader.id, viewer_only.id, renter.id])
    _api(client, reader, "POST", f"/api/shared/annotations/{it['id']}/copy", 403)                     # this share does not allow it
    _share(client, admin, it["id"], user_ids=[reader.id, viewer_only.id, renter.id], can_copy=True)
    copied = _api(client, reader, "POST", f"/api/shared/annotations/{it['id']}/copy", 201)
    mine = client.get(f"/api/annotations/{copied['annotation_id']}", headers=reader.headers).json()
    assert mine["original_text"] == TEXT and mine["source_name"] == "Shared: Good example" and len(json.loads(mine["ner_tags"])) == 120
    _api(client, reader, "POST", f"/api/shared/annotations/{it['id']}/copy", 409)
    assert _mine_items(client, reader)[it["id"]]["copied"] is True
    assert client.post(f"/api/shared/annotations/{it['id']}/copy", headers=viewer_only.headers).status_code == 403     # no annotations.save
    _api(client, renter, "POST", f"/api/shared/annotations/{it['id']}/copy", 201)
    assert renter.me["rent_used_analyses"] == 0                                                         # copying is not an analysis


def test_access_ends_like_files_and_the_copy_in_the_history_stays(client, main_module, admin, item, viewer):
    reader, member = viewer(), viewer()
    gid = _api(client, admin, "POST", "/api/admin/groups", 201, json={"name": f"A{time.time_ns()}"})["id"]
    _api(client, admin, "POST", f"/api/admin/groups/{gid}/members", json={"user_ids": [member.id]})
    it = item()
    _, sent = _share(client, admin, it["id"], user_ids=[reader.id], can_copy=True)
    _share(client, admin, it["id"], group_ids=[gid])
    copy_id = _api(client, reader, "POST", f"/api/shared/annotations/{it['id']}/copy", 201)["annotation_id"]
    _api(client, admin, "DELETE", f"/api/admin/groups/{gid}/members/{member.id}")
    assert _mine_items(client, member) == {}
    _api(client, member, "GET", f"/api/shared/annotations/{it['id']}", 404)
    _api(client, admin, "POST", f"/api/admin/annotation-shares/{sent['share_id']}/revoke")
    assert _mine_items(client, reader) == {}
    assert client.get(f"/api/annotations/{copy_id}", headers=reader.headers).status_code == 200
    _share(client, admin, it["id"], user_ids=[reader.id], expires_on=datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat())
    db = main_module.SessionLocal()
    for s in db.query(main_module.AnnotationShareDB).filter_by(item_id=it["id"]).all():
        s.expires_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="microseconds")
    db.commit()
    db.close()
    assert _mine_items(client, reader) == {}
    _share(client, admin, it["id"], user_ids=[reader.id])
    _api(client, admin, "DELETE", f"/api/admin/shared-annotations/{it['id']}/recipients/{reader.id}")
    assert _mine_items(client, reader) == {}
    _share(client, admin, it["id"], user_ids=[reader.id])
    _api(client, admin, "DELETE", f"/api/admin/shared-annotations/{it['id']}")
    assert _mine_items(client, reader) == {} and client.get(f"/api/annotations/{copy_id}", headers=reader.headers).status_code == 200


def test_the_author_sees_how_many_people_not_who(client, admin, saved, item, viewer):
    author, ann_id = saved
    it = item()
    assert _api(client, author, "GET", "/api/shared/my-work")["items"] == []
    a, b = viewer(), viewer()
    _share(client, admin, it["id"], user_ids=[a.id, b.id])
    _share(client, admin, it["id"], user_ids=[a.id])
    mine = _api(client, author, "GET", "/api/shared/my-work")["items"]
    assert mine == [{"source": f"saved work #{ann_id}", "users": 2, "since": mine[0]["since"]}]
    assert a.name not in json.dumps(mine)


def test_approved_task_work_can_be_shared(client, admin, viewer):
    worker, reader = viewer("annotator", ()), viewer()
    t = _api(client, admin, "POST", "/api/admin/tasks", 201, json={"title": "Names", "kind": "ner", "text": "Alice met Bob."})
    _assign(client, admin, t["id"], user_ids=[worker.id])
    aid = _mine(client, worker)[t["id"]]["id"]
    _api(client, worker, "PUT", f"/api/tasks/{aid}/draft", json={"version": 0, "entities": [{"word": "Bob", "entity_group": "PER"}]})
    _api(client, worker, "POST", f"/api/tasks/{aid}/submit", json={"version": 1})
    _api(client, admin, "POST", "/api/admin/shared-annotations", 400, json={"task_assignment_id": aid})       # not approved yet
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/approve", json={})
    it = _api(client, admin, "POST", "/api/admin/shared-annotations", 201, json={"task_assignment_id": aid, "show_author": True})
    assert (it["source"], it["entity_count"], it["author"]) == ("task: Names", 1, worker.name)
    _share(client, admin, it["id"], user_ids=[reader.id])
    page = _api(client, reader, "GET", f"/api/shared/annotations/{it['id']}")
    assert page["text"] == "Alice met Bob." and page["entities"][0]["word"] == "Bob" and page["author"] == worker.name


def test_deleting_the_author_deletes_their_shared_work(client, admin, saved, item, viewer):
    author, _ = saved
    reader = viewer()
    it = item()
    _share(client, admin, it["id"], user_ids=[reader.id])
    _api(client, admin, "DELETE", f"/api/admin/users/{author.id}", params={"confirm_username": author.name})
    assert _mine_items(client, reader) == {}
    _api(client, admin, "GET", f"/api/admin/shared-annotations/{it['id']}", 404)


def test_other_people_and_non_admins_cannot_reach_it(client, admin, item, viewer):
    reader, other = viewer(), viewer()
    it = item()
    _share(client, admin, it["id"], user_ids=[reader.id], can_copy=True)
    _api(client, other, "GET", f"/api/shared/annotations/{it['id']}", 404)
    _api(client, other, "POST", f"/api/shared/annotations/{it['id']}/copy", 404)
    for method, path in (("GET", "/api/admin/shared-annotations"), ("POST", "/api/admin/shared-annotations"), ("GET", f"/api/admin/shared-annotations/{it['id']}"),
                         ("DELETE", f"/api/admin/shared-annotations/{it['id']}")):
        assert client.request(method, path, json={"annotation_id": 1}, headers=reader.headers).status_code == 403
    detail = _api(client, admin, "GET", f"/api/admin/shared-annotations/{it['id']}")
    assert [r["username"] for r in detail["recipients"]] == [reader.name] and detail["recipients"][0]["can_copy"] is True
