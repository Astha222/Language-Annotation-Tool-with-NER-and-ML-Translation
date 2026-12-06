"""Line / row / column correction of uploaded documents: the layout (PDF pages, spreadsheet cells) found when a file is read,
kept with the saved analysis, and the parts a person marked as checked."""
import json

import pytest

import doc_extract as d
from test_api import upload, wait_for
from test_access_policies import _headers, admin, give, new_account  # noqa: F401  (shared fixtures)
from test_shared_files import _api, _share, _upload


def _layout(path, name=None):
    return d.extract_with_layout(path, name or path.name)


def _cells(text, layout):
    return [(row, col, text[s:e]) for s, e, _sheet, row, col in layout["cells"]]


# ── reading files ───────────────────────────────────────────────────────────
def test_csv_cells_point_into_the_text(tmp_path):
    p = tmp_path / "people.csv"
    p.write_text('name,city,note\nAsha Rao,  Delhi ,"line one\nline two"\n,,\nRavi,Mumbai,\n', encoding="utf-8")
    text, info, layout = _layout(p)
    assert text == "name | city | note\nAsha Rao | Delhi | line one line two\nRavi | Mumbai"   # a cell is always one line
    assert info == {"rows": 3} and layout["kind"] == "table" and layout["sheets"] == [None]
    assert _cells(text, layout) == [(1, 1, "name"), (1, 2, "city"), (1, 3, "note"), (2, 1, "Asha Rao"), (2, 2, "Delhi"),
                                    (2, 3, "line one line two"), (4, 1, "Ravi"), (4, 2, "Mumbai")]   # the empty row keeps its number


def test_xlsx_cells_keep_sheet_row_and_column(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "People  List"
    ws["B2"], ws["C2"], ws["B3"], ws["D3"] = "Name", "Org", "Satya", "Microsoft\nCorp"
    wb.create_sheet("Two").append(["Pune"])
    p = tmp_path / "d.xlsx"
    wb.save(p)
    text, info, layout = _layout(p)
    assert text == "[Sheet: People List]\nName | Org\nSatya | Microsoft Corp\n[Sheet: Two]\nPune"
    assert info == {"sheets": 2, "rows": 3} and layout["sheets"] == ["People List", "Two"]
    assert [(sh, r, c, text[s:e]) for s, e, sh, r, c in layout["cells"]] == [
        (0, 2, 2, "Name"), (0, 2, 3, "Org"), (0, 3, 2, "Satya"), (0, 3, 4, "Microsoft Corp"), (1, 1, 1, "Pune")]


def test_pdf_pages_say_where_each_page_starts(tmp_path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    p = tmp_path / "r.pdf"
    c = canvas.Canvas(str(p))
    for n in (1, 2, 3):
        if n != 2:                                              # page 2 is empty
            c.drawString(50, 800, f"Page {n} begins. Sundar Pichai visited Delhi.")
        c.showPage()
    c.save()
    text, info, layout = _layout(p)
    assert info["pages"] == 3 and layout["kind"] == "pages"
    assert [no for no, _ in layout["pages"]] == [1, 3]
    for no, start in layout["pages"]:
        assert text[start:].startswith(f"Page {no} begins.")


def test_other_formats_have_no_layout_and_extract_text_is_unchanged(tmp_path):
    p = tmp_path / "n.txt"
    p.write_text("Asha met Ravi.\n\nThen Delhi.", encoding="utf-8")
    assert _layout(p)[2] is None
    q = tmp_path / "t.csv"
    q.write_text("a,b\n", encoding="utf-8")
    assert d.extract_text(q, "t.csv") == ("a | b", {"rows": 1})                     # callers of extract_text see no layout


def test_too_many_cells_means_no_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "MAX_LAYOUT_CELLS", 3)
    p = tmp_path / "t.csv"
    p.write_text("a,b\nc,d\n", encoding="utf-8")
    text, _, layout = _layout(p)
    assert text == "a | b\nc | d" and layout is None


def test_remap_follows_the_tidy_step():
    old = "Asha\t\tRao  met\r\n\n\n\nRavi "
    new = d._tidy(old)
    assert new == "Asha Rao met\n\nRavi"
    moved = d._remap({"kind": "table", "sheets": [None], "cells": [[0, 9, 0, 1, 1], [19, 23, 0, 2, 1]]}, old, new)
    assert [new[s:e] for s, e, *_ in moved["cells"]] == ["Asha Rao", "Ravi"]
    pages = d._remap({"kind": "pages", "pages": [[1, 0], [2, 19]]}, old, new)
    assert [new[s:s + 4] for _, s in pages["pages"]] == ["Asha", "Ravi"]


# ── upload, analysis and the structure endpoint ─────────────────────────────
CSV = b"name,company\nSundar Pichai,Google\nSatya Nadella,Microsoft\n"


def _analysed(client, auth, name="people.csv", content=CSV):
    r = upload(client, auth, name=name, content=content)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert "layout" not in doc and "layout" not in doc["info"]          # the upload answer stays small
    job_id = client.post(f"/api/documents/{doc['doc_id']}/analyze", json={"mode": "ner", "source_lang": "en"}, headers=auth).json()["job_id"]
    job = wait_for(client, auth, job_id)
    assert job["status"] == "done", job
    return job["result"]["annotation_id"]


def test_an_analysed_spreadsheet_keeps_its_cells(client, auth, auth2):
    aid = _analysed(client, auth)
    saved = client.get(f"/api/annotations/{aid}", headers=auth).json()
    st = client.get(f"/api/annotations/{aid}/structure", headers=auth).json()
    text = saved["original_text"]
    assert st["checked"] == [] and st["checked_percent"] is None
    assert [text[s:e] for s, e, *_ in st["layout"]["cells"]] == ["name", "company", "Sundar Pichai", "Google", "Satya Nadella", "Microsoft"]
    assert all(text[e["start"]:e["end"]] == e["word"] for e in json.loads(saved["ner_tags"]))   # entities have places, too
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth2).status_code == 404     # only the owner


def test_typed_text_has_no_layout(client, auth):
    aid = client.post("/api/annotations", json={"original_text": "Asha met Ravi.", "ner_tags": "[]"}, headers=auth).json()["id"]
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json() == {"layout": None, "checked": [], "checked_percent": None}


def test_checked_ranges_are_merged_and_counted(client, main_module, auth):
    aid = _analysed(client, auth)
    text = client.get(f"/api/annotations/{aid}", headers=auth).json()["original_text"]
    first_line = len(text.split("\n")[0])
    r = client.put(f"/api/annotations/{aid}", json={"checked": [[5, first_line], [0, 4], [3, 6]]}, headers=auth)
    assert r.status_code == 200 and r.json()["checked_percent"] > 0
    st = client.get(f"/api/annotations/{aid}/structure", headers=auth).json()
    assert st["checked"] == [[0, first_line]]
    visible = sum(1 for ch in text if not ch.isspace())
    assert st["checked_percent"] == int(100 * sum(1 for ch in text[:first_line] if not ch.isspace()) / visible)
    assert client.get("/api/annotations", headers=auth).json()[0]["checked_percent"] == st["checked_percent"]
    client.put(f"/api/annotations/{aid}", json={"checked": [[0, len(text)]]}, headers=auth)
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json()["checked_percent"] == 100
    doc = main_module.ner_collection.find_one({"annotation_id": aid})
    assert doc["layout_json"] and doc["ner_tags"]                       # saving progress keeps the rest


@pytest.mark.parametrize("bad", [[[0, 0]], [[-1, 3]], [[2, 1]], [[0, 10_000]], [[1, 2, 3]], [[1]]])
def test_bad_checked_ranges_change_nothing(client, auth, bad):
    aid = _analysed(client, auth)
    before = client.get(f"/api/annotations/{aid}", headers=auth).json()
    r = client.put(f"/api/annotations/{aid}", json={"checked": bad, "ner_tags": "[]"}, headers=auth)
    assert r.status_code in (400, 422)
    assert client.get(f"/api/annotations/{aid}", headers=auth).json()["ner_tags"] == before["ner_tags"]
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json()["checked"] == []


def test_entities_and_progress_are_saved_together(client, auth):
    aid = _analysed(client, auth)
    tags = json.dumps([{"word": "Google", "entity_group": "ORG", "start": 27, "end": 33, "manual": True}])
    r = client.put(f"/api/annotations/{aid}", json={"ner_tags": tags, "checked": [[0, 12]]}, headers=auth)
    assert r.status_code == 200 and json.loads(r.json()["ner_tags"])[0]["word"] == "Google"
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json()["checked"] == [[0, 12]]


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_a_changed_text_drops_the_layout_and_the_progress(client, auth, method):
    aid = _analysed(client, auth)
    client.put(f"/api/annotations/{aid}", json={"checked": [[0, 4]]}, headers=auth)
    same = client.get(f"/api/annotations/{aid}", headers=auth).json()["original_text"]
    client.request(method, f"/api/annotations/{aid}", json={"original_text": same, "translated_text": "x"}, headers=auth)
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json()["checked"] == [[0, 4]]   # same text: kept
    client.request(method, f"/api/annotations/{aid}", json={"original_text": "Something else entirely"}, headers=auth)
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json() == {"layout": None, "checked": [], "checked_percent": None}


def test_the_admin_list_shows_the_progress(client, main_module, admin, new_account, give):
    account = give(new_account(), "annotator", ["documents.upload"])
    aid = _analysed(client, account.headers)
    client.put(f"/api/annotations/{aid}", json={"checked": [[0, 4]]}, headers=account.headers)
    items = _api(client, admin, "GET", f"/api/admin/annotations?user_id={account.id}")["items"]
    assert items[0]["id"] == aid and items[0]["checked_percent"] > 0
    assert _api(client, admin, "GET", f"/api/admin/annotations/{aid}")["checked_percent"] == items[0]["checked_percent"]


def test_a_shared_spreadsheet_keeps_its_layout_until_it_is_deleted(client, main_module, providers, admin, new_account, give):
    f = _upload(client, admin, name="team.csv", content=CSV)
    db = main_module.SessionLocal()
    try:
        row = db.get(main_module.SharedFileDB, f["id"])
        layout_file = main_module._layout_path(row)
    finally:
        db.close()
    assert json.loads(layout_file.read_text(encoding="utf-8"))["kind"] == "table"
    account = give(new_account(), "ner", ["shared.view"])
    _share(client, admin, f["id"], user_ids=[account.id], can_analyze=True)
    r = _api(client, account, "POST", f"/api/shared/files/{f['id']}/analyze", 202, json={"mode": "ner", "source_lang": "en"})
    aid = wait_for(client, account.headers, r["job_id"])["result"]["annotation_id"]
    cells = _api(client, account, "GET", f"/api/annotations/{aid}/structure")["layout"]["cells"]
    assert len(cells) == 6
    _api(client, admin, "DELETE", f"/api/admin/files/{f['id']}")
    assert not layout_file.exists()


def test_review_shows_the_progress_and_patch_saves_it_with_the_entities(client, auth):
    aid = _analysed(client, auth)
    client.patch(f"/api/annotations/{aid}/review", json={"review_status": "approved"}, headers=auth)
    r = client.put(f"/api/annotations/{aid}", json={"checked": [[0, 4]]}, headers=auth)            # progress only: still approved
    assert r.status_code == 200 and r.json()["review_status"] == "approved"
    item = next(i for i in client.get("/api/review", headers=auth).json()["items"] if i["id"] == aid)
    assert item["checked_percent"] == r.json()["checked_percent"] > 0
    r = client.patch(f"/api/annotations/{aid}", json={"ner_tags": "[]", "checked": [[0, 12]]}, headers=auth)   # corrected entities
    assert r.status_code == 200 and r.json()["review_status"] == "pending" and r.json()["checked_percent"] > item["checked_percent"]
    assert client.get(f"/api/annotations/{aid}/structure", headers=auth).json()["checked"] == [[0, 12]]


def test_an_entity_is_cut_at_line_breaks_and_between_cells():
    from main import _split_at_breaks
    text = "Air India flew from Delhi.\nInfosys opened an office.\n\n -- \nPune"
    joined = {"entity_group": "ORG", "start": 20, "end": 34, "word": "Delhi.\nInfosys", "score": 0.9}
    keep = {"entity_group": "ORG", "start": 0, "end": 9, "word": "Air India", "score": 0.8}
    junk = {"entity_group": "LOC", "start": 52, "end": 63, "word": "x"}                           # only "--" and "Pune" between breaks
    out = _split_at_breaks(text, [keep, joined, junk])
    assert [(e["word"], e["start"], e["end"]) for e in out] == [("Air India", 0, 9), ("Delhi.", 20, 26), ("Infosys", 27, 34),
                                                                  ("Pune", 59, 63)]
    assert all(e["score"] == 0.9 for e in out[1:3])
    row = "Satya Nadella | Microsoft | Redmond"
    e = {"entity_group": "PER", "start": 0, "end": 25, "word": row[:25]}
    assert [x["word"] for x in _split_at_breaks(row, [e], {"kind": "table"})] == ["Satya Nadella", "Microsoft"]
    assert _split_at_breaks(row, [e]) == [e]                                  # not a spreadsheet: " | " is ordinary text
