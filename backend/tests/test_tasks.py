"""Step 4: tasks. The admin gives users work on a text; a task gives no permission of its own; approved work is final."""
import csv
import io
import time
from datetime import datetime, timedelta, timezone

import pytest

import access_policy
from test_access_policies import _change, _log, admin, give, new_account, rented  # noqa: F401  (shared fixtures)
from test_api import wait_for
from test_shared_files import _api, _upload

TEXT = "Alice met Bob in Paris. Alice works with Carol in Delhi."


@pytest.fixture
def worker(new_account, give):
    def make(policy="annotator", extras=()):
        return give(new_account(), policy, list(extras))
    return make


@pytest.fixture
def task(client, admin):
    def make(expected=201, **body):
        return _api(client, admin, "POST", "/api/admin/tasks", expected, json={"title": "Check the names", "kind": "ner", "text": TEXT, **body})
    return make


@pytest.fixture
def group(client, admin):
    def make(*accounts):
        gid = _api(client, admin, "POST", "/api/admin/groups", 201, json={"name": f"T{time.time_ns()}"})["id"]
        if accounts:
            _api(client, admin, "POST", f"/api/admin/groups/{gid}/members", json={"user_ids": [a.id for a in accounts]})
        return gid
    return make


def _assign(client, admin, task_id, expected=201, **body):
    plan = _api(client, admin, "POST", f"/api/admin/tasks/{task_id}/assign/preview", json=body)
    out = _api(client, admin, "POST", f"/api/admin/tasks/{task_id}/assign", expected, json={**body, "fingerprint": plan["fingerprint"]})
    return plan, out


def _mine(client, who):
    return {a["task"]["id"]: a for a in _api(client, who, "GET", "/api/tasks")["tasks"]}


def _run(client, who, assignment_id):
    job = wait_for(client, who.headers, _api(client, who, "POST", f"/api/tasks/{assignment_id}/run", 202)["job_id"])
    assert job["status"] == "done", job
    return _api(client, who, "GET", f"/api/tasks/{assignment_id}")


# ── the permission ──────────────────────────────────────────────────────────
def test_tasks_are_an_extra_for_ner_and_translate_and_part_of_annotator():
    assert "tasks.work" in access_policy.permissions_for("annotator")
    for policy in ("ner", "translate"):
        assert "tasks.work" not in access_policy.permissions_for(policy)                     # off by default
        assert "tasks.work" in access_policy.permissions_for(policy, ["tasks.work"])
    assert "tasks.work" not in access_policy.permissions_for("viewer", ["tasks.work"])
    with pytest.raises(ValueError):
        access_policy.validate("viewer", ["tasks.work"])
    assert access_policy.PLANNED == {}


def test_without_the_permission_there_are_no_tasks(client, worker):
    for account in (worker("ner"), worker("viewer"), worker("translate")):
        assert client.get("/api/tasks", headers=account.headers).status_code == 403


# ── making a task ───────────────────────────────────────────────────────────
def test_a_task_needs_a_title_a_kind_and_one_text(client, admin, task):
    for bad, code in (({"title": "  "}, 400), ({"kind": "summarise"}, 400), ({"kind": "translate"}, 400), ({"text": "   "}, 400),
                      ({"text": "x" * 100_001}, 413), ({"shared_file_id": 1}, 400), ({"due_on": "31-12-2026"}, 400),
                      ({"due_on": "2020-01-01"}, 400), ({"instructions": "x" * 2001}, 400)):
        task(code, **bad)
    t = task(title="  Names   in  the  report ", kind="both", target_lang="fr", instructions="Mark people and places.", due_on="2030-01-31",
             text="Line one\r\nLine two\rLine three")
    assert (t["title"], t["kind"], t["target_lang"], t["due_on"]) == ("Names in the report", "both", "fr", "2030-01-31")
    assert t["due_at"].endswith("18:30:00.000000+00:00") and t["chars"] == len("Line one\nLine two\nLine three")       # one kind of line end
    assert task(kind="ner", target_lang="hi")["target_lang"] is None


def test_a_task_from_a_library_file_keeps_its_own_copy(client, admin, task):
    stored = _upload(client, admin, "story.txt", TEXT.encode())
    t = task(text=None, shared_file_id=stored["id"])
    _api(client, admin, "DELETE", f"/api/admin/files/{stored['id']}")
    details = _api(client, admin, "GET", f"/api/admin/tasks/{t['id']}")
    assert details["text_preview"] == TEXT and details["shared_file_id"] == stored["id"]
    no_text = _upload(client, admin, "scan.pdf", b"%PDF-1.4 not really a pdf")
    task(400, text=None, shared_file_id=no_text["id"])
    task(400, shared_file_id=stored["id"])                                      # a text and a file: which one?


# ── giving it to people ─────────────────────────────────────────────────────
def test_the_preview_says_who_cannot_get_it_and_why(client, admin, task, worker, new_account):
    ok = worker("annotator")
    no_tasks = worker("ner")
    ner_only = worker("ner", ["tasks.work"])
    waiting = new_account()
    t = task(kind="both", target_lang="fr")
    plan = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview",
                json={"user_ids": [ok.id, no_tasks.id, ner_only.id, waiting.id]})
    assert [r["username"] for r in plan["recipients"]] == [ok.name]
    reasons = {e["username"]: e["reason"] for e in plan["excluded"]}
    assert reasons == {no_tasks.name: "No permission to work on tasks", ner_only.name: "Cannot translate (account policy)", waiting.name: "Waiting for approval"}
    _assign(client, admin, t["id"], user_ids=[ok.id, no_tasks.id])
    again = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", json={"user_ids": [ok.id]})
    assert again["recipients"] == [] and again["excluded"][0]["reason"] == "Already has this task"
    assert list(_mine(client, ok)) == [t["id"]] and _mine(client, ok)[t["id"]]["status"] == "assigned"
    assert task(kind="ner")["id"] not in _mine(client, ok)


def test_a_changed_list_is_not_sent_and_later_members_do_not_get_it(client, admin, task, worker, group):
    first, joiner = worker(), worker()
    gid = group(first)
    t = task()
    plan = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", json={"group_ids": [gid]})
    _api(client, admin, "POST", f"/api/admin/groups/{gid}/members", json={"user_ids": [joiner.id]})
    _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign", 409, json={"group_ids": [gid], "fingerprint": plan["fingerprint"]})
    _assign(client, admin, t["id"], user_ids=[first.id])
    assert t["id"] not in _mine(client, joiner)
    assert _mine(client, first)[t["id"]]["via"] == "chosen"
    _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", 400, json={})


def test_leaving_the_group_keeps_the_task_but_the_admin_can_take_it_away(client, main_module, admin, task, worker, group):
    account = worker()
    gid = group(account)
    t = task()
    _assign(client, admin, t["id"], group_ids=[gid])
    _api(client, admin, "DELETE", f"/api/admin/groups/{gid}/members/{account.id}")
    aid = _mine(client, account)[t["id"]]["id"]                                 # agreed: the work may have started
    assert main_module._job_access_problem(account.id, "ner", None, aid) is None
    _api(client, admin, "DELETE", f"/api/admin/task-assignments/{aid}")
    assert t["id"] not in _mine(client, account)
    _api(client, account, "GET", f"/api/tasks/{aid}", 404)
    assert main_module._job_access_problem(account.id, "ner", None, aid) == "This task can no longer be worked on."
    assert _log(main_module, user_id=account.id, action="admin.task_unassign")


# ── doing the work ──────────────────────────────────────────────────────────
def test_run_correct_submit_return_and_approve(client, main_module, admin, task, worker, providers):
    account = worker()
    t = task(kind="both", target_lang="fr", instructions="People only.")
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    page = _api(client, account, "GET", f"/api/tasks/{aid}/text")
    assert page["text"] == TEXT and page["pages"] == 1
    _api(client, account, "POST", f"/api/tasks/{aid}/submit", 400, json={"version": 0})          # nothing done yet

    work = _run(client, account, aid)
    assert work["status"] == "in_progress" and work["version"] == 1 and work["translation"] in ("AZ:" + TEXT, "LOC:" + TEXT)   # stand-in translators
    assert {e["word"] for e in work["entities"]} >= {"Alice", "Bob", "Paris"}
    assert all(TEXT[e["start"]:e["end"]] == e["word"] for e in work["entities"])
    history = client.get(f"/api/annotations/{work['annotation_id']}", headers=account.headers)
    assert history.status_code == 200 and history.json()["source_name"] == "Task: Check the names"            # also in the History

    second = TEXT.index("Alice", 1)
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 400, json={"version": 1, "entities": work["entities"] + [{"word": "Alice", "entity_group": "PER"}]})
    # a new "Alice" without a place goes to the first one not marked yet, even when it comes first in the list
    kept = [{"word": "Alice", "entity_group": "PER"}] + [e for e in work["entities"] if e["word"] not in ("Bob", "Carol") and e["start"] != second]
    saved = _api(client, account, "PUT", f"/api/tasks/{aid}/draft", json={"version": 1, "entities": kept, "translation": "Alice a rencontré Bob."})
    alices = [e for e in saved["entities"] if e["word"] == "Alice"]
    assert saved["version"] == 2 and "Bob" not in {e["word"] for e in saved["entities"]} and saved["translation"] == "Alice a rencontré Bob."
    assert sorted(e["start"] for e in alices) == [0, second] and [e["start"] for e in alices if e.get("manual")] == [second]
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 409, json={"version": 1, "translation": "old window"})
    _api(client, account, "POST", f"/api/tasks/{aid}/submit", 409, json={"version": 1})

    out = _api(client, account, "POST", f"/api/tasks/{aid}/submit", json={"version": 2})
    assert out == {"status": "submitted", "late": False}
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 409, json={"version": 2, "translation": "x"})
    _api(client, account, "POST", f"/api/tasks/{aid}/run", 409)

    opened = _api(client, admin, "GET", f"/api/admin/task-assignments/{aid}")
    assert opened["translation"] == "Alice a rencontré Bob." and opened["text"] == TEXT and opened["username"] == account.name
    assert _log(main_module, user_id=account.id, action="admin.task_open")
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/return", 400, json={"comment": "  "})
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/return", json={"comment": "Carol is a person too."})
    mine = _mine(client, account)[t["id"]]
    assert (mine["status"], mine["review_comment"]) == ("returned", "Carol is a person too.")

    fixed = saved["entities"] + [{"word": "Carol", "entity_group": "PER"}]
    saved = _api(client, account, "PUT", f"/api/tasks/{aid}/draft", json={"version": 2, "entities": fixed})
    assert saved["status"] == "returned" and saved["version"] == 3
    _api(client, account, "POST", f"/api/tasks/{aid}/submit", json={"version": 3})
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/approve", json={"comment": "Good"})
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/approve", 409, json={})
    final = _api(client, account, "GET", f"/api/tasks/{aid}")
    assert final["status"] == "approved" and "Carol" in {e["word"] for e in final["entities"]}
    _api(client, account, "GET", f"/api/tasks/{aid}/text", 403)                    # closed: the result is in the History
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 409, json={"version": 3, "translation": "x"})
    counts = next(x for x in _api(client, admin, "GET", "/api/admin/tasks")["tasks"] if x["id"] == t["id"])["counts"]
    assert (counts["approved"], counts["total"], counts["late"]) == (1, 1, 0)
    actions = [r["action"] for r in _log(main_module, user_id=account.id) if r["action"].startswith(("task.", "admin.task"))]
    assert actions[:4] == ["admin.task_assign", "task.view", "task.run", "task.save"] and actions.count("task.submit") == 2
    assert actions[-1] == "admin.task_approve"


def test_entities_must_match_the_task_text(client, admin, task, worker):
    account = worker()
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    for bad in ([{"word": "Zanzibar", "entity_group": "LOC"}], [{"word": "Alice", "entity_group": "PER", "start": 4, "end": 9}],
                [{"word": "Alice", "entity_group": "1PER"}], [{"word": "", "entity_group": "PER"}], [{"entity_group": "PER"}]):
        _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 400, json={"version": 0, "entities": bad})
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", 400, json={"version": 0, "translation": "no translation in an NER task"})
    out = _api(client, account, "PUT", f"/api/tasks/{aid}/draft", json={"version": 0, "entities": []})
    assert out["status"] == "in_progress" and out["entities"] == []
    assert _api(client, account, "POST", f"/api/tasks/{aid}/submit", json={"version": 1})["status"] == "submitted"   # "no entities" is an answer


def test_editor_corrections_keep_doubt_and_who_made_them(client, admin, task, worker):
    """What the entity editor on My Tasks saves: placed entities, a model score or a manual mark, and Doubt. The admin sees the same."""
    account = worker()
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    sent = [{"word": "Alice", "entity_group": "PER", "start": 0, "end": 5, "score": 0.98765},             # from the model, unchanged
            {"word": "Paris", "entity_group": "LOC", "start": 17, "end": 22, "score": 0.41, "doubt": True},   # the person is not sure
            {"word": "Delhi", "entity_group": "LOC", "start": 50, "end": 55, "manual": True},                # tagged by the person
            {"word": "Carol", "entity_group": "PER", "start": 41, "end": 46, "doubt": "yes"}]                # only true counts
    saved = _api(client, account, "PUT", f"/api/tasks/{aid}/draft", json={"version": 0, "entities": sent})
    assert saved["entities"] == [
        {"word": "Alice", "entity_group": "PER", "start": 0, "end": 5, "score": 0.9877},
        {"word": "Paris", "entity_group": "LOC", "start": 17, "end": 22, "score": 0.41, "doubt": True},
        {"word": "Carol", "entity_group": "PER", "start": 41, "end": 46, "manual": True},
        {"word": "Delhi", "entity_group": "LOC", "start": 50, "end": 55, "manual": True},
    ]
    assert _api(client, account, "POST", f"/api/tasks/{aid}/submit", json={"version": 1})["status"] == "submitted"
    work = _api(client, admin, "GET", f"/api/admin/task-assignments/{aid}")
    assert [e.get("doubt", False) for e in work["entities"]] == [False, True, False, False]


def test_work_after_the_last_day_is_marked_late(client, main_module, admin, task, worker):
    account = worker()
    t = task(due_on=datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat())
    _assign(client, admin, t["id"], user_ids=[account.id])
    db = main_module.SessionLocal()
    db.get(main_module.TaskDB, t["id"]).due_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="microseconds")
    db.commit()
    db.close()
    mine = _mine(client, account)[t["id"]]
    assert mine["overdue"] is True
    _api(client, account, "PUT", f"/api/tasks/{mine['id']}/draft", json={"version": 0, "entities": [{"word": "Bob", "entity_group": "PER"}]})
    assert _api(client, account, "POST", f"/api/tasks/{mine['id']}/submit", json={"version": 1}) == {"status": "submitted", "late": True}
    row = next(r for r in csv.DictReader(io.StringIO(client.get(f"/api/admin/tasks/{t['id']}/export", headers=admin.headers).text)))
    assert (row["username"], row["status"], row["late"], row["entities"]) == (account.name, "submitted", "yes", "1")


def test_nobody_else_can_see_or_change_the_work(client, admin, task, worker):
    owner, other = worker(), worker()
    t = task()
    _assign(client, admin, t["id"], user_ids=[owner.id])
    aid = _mine(client, owner)[t["id"]]["id"]
    for method, path, body in (("GET", "", None), ("GET", "/text", None), ("POST", "/run", None), ("PUT", "/draft", {"version": 0, "entities": []}),
                               ("POST", "/submit", {"version": 0})):
        assert client.request(method, f"/api/tasks/{aid}{path}", json=body, headers=other.headers).status_code == 404
    for path in (f"/api/admin/tasks/{t['id']}", f"/api/admin/task-assignments/{aid}", f"/api/admin/tasks/{t['id']}/export"):
        assert client.get(path, headers=owner.headers).status_code == 403


def test_losing_the_permission_closes_the_task(client, admin, task, worker, give):
    account = worker("ner", ["tasks.work"])
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    give(account, "ner", [])
    assert client.get(f"/api/tasks/{aid}", headers=account.headers).status_code == 403
    give(account, "translate", ["tasks.work"])                                  # can work on tasks, but this one needs NER
    assert client.get(f"/api/tasks/{aid}", headers=account.headers).status_code == 403


def test_cancel_hides_the_task_and_delete_removes_it(client, main_module, admin, task, worker):
    account = worker()
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/cancel")
    assert t["id"] not in _mine(client, account)
    _api(client, account, "GET", f"/api/tasks/{aid}", 404)
    assert main_module._job_access_problem(account.id, "ner", None, aid) == "This task can no longer be worked on."
    plan = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", json={"user_ids": [worker().id]})
    _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign", 400, json={"user_ids": [plan["recipients"][0]["id"]], "fingerprint": plan["fingerprint"]})
    assert _api(client, admin, "GET", f"/api/admin/tasks/{t['id']}")["cancelled_at"]
    _api(client, admin, "DELETE", f"/api/admin/tasks/{t['id']}")
    _api(client, admin, "GET", f"/api/admin/tasks/{t['id']}", 404)
    _api(client, admin, "GET", f"/api/admin/task-assignments/{aid}", 404)


def test_the_admin_cannot_have_tasks(client, admin, task):
    t = task()
    me = _api(client, admin, "GET", "/api/auth/me")
    plan = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", json={"user_ids": [me["id"]]})
    assert plan["recipients"] == [] and plan["excluded"][0]["reason"] == "The admin cannot have tasks."
    everyone = _api(client, admin, "POST", f"/api/admin/tasks/{t['id']}/assign/preview", json={"all_users": True})
    assert me["id"] not in [r["id"] for r in everyone["recipients"] + everyone["excluded"]]


def test_the_export_and_the_log_hold_no_text_and_no_formulas(client, main_module, admin, task, worker):
    account = worker()
    secret = "Zanzibarsecret"
    t = task(text=f"{secret} met Bob.")
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    _api(client, account, "GET", f"/api/tasks/{aid}/text")
    _api(client, account, "PUT", f"/api/tasks/{aid}/draft", json={"version": 0, "entities": [{"word": secret, "entity_group": "PER"}]})
    _api(client, account, "POST", f"/api/tasks/{aid}/submit", json={"version": 1})
    _api(client, admin, "POST", f"/api/admin/task-assignments/{aid}/return", json={"comment": "=HYPERLINK(\"x\")"})
    exported = client.get(f"/api/admin/tasks/{t['id']}/export", headers=admin.headers)
    assert exported.headers["content-disposition"] == f"attachment; filename=task-{t['id']}.csv" and secret not in exported.text
    assert next(csv.DictReader(io.StringIO(exported.text)))["review_comment"].startswith("'=")
    rows = _log(main_module, user_id=account.id)
    assert rows and not any(secret in str(v) for r in rows for v in r.values())


def test_a_rented_id_pays_for_task_analyses(client, main_module, admin, task, rented, providers):
    account = rented(analyses=1, policy="ner", extras=("tasks.work",))
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    aid = _mine(client, account)[t["id"]]["id"]
    _run(client, account, aid)
    assert account.me["rent_used_analyses"] == 1
    assert client.post(f"/api/tasks/{aid}/run", headers=account.headers).status_code in (403, 429)        # the limit is reached


def test_deleting_an_account_removes_its_tasks(client, main_module, admin, task, worker):
    account = worker()
    t = task()
    _assign(client, admin, t["id"], user_ids=[account.id])
    _api(client, admin, "DELETE", f"/api/admin/users/{account.id}", params={"confirm_username": account.name})
    assert _api(client, admin, "GET", f"/api/admin/tasks/{t['id']}")["assignments"] == []
