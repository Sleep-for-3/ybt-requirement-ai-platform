"""Q03 regression & benchmark tests: O(1) dashboard query batching + pagination + summary parity."""

from __future__ import annotations

from fastapi.encoders import jsonable_encoder
from sqlalchemy import event

from app.models import Requirement
from app.services.requirement_delivery_status import build_delivery_status
from app.services.requirement_scope import batch_document_contents, content_digest, document_content
from test_requirement_snapshot_api import snapshot_api, snapshot_db  # noqa: F401


def test_batch_document_contents_matches_single_document_content_exactly(snapshot_api) -> None:
    client, db, project, field, req, _ = snapshot_api
    # Create a second requirement (live) and edit the first one (revision-backed)
    req2 = Requirement(name="Q03 Live Req", project_id=project.id, version=1, scope_json=dict(req.scope_json))
    db.add(req2)
    db.commit()

    base = f"/projects/{project.id}/requirements/{req.id}"
    assert client.post(base + "/revisions", json={"expected_version": 1}).status_code == 201
    rev_doc = client.get(base + "/document").json()
    edit = client.put(
        f"{base}/fields/{field.id}",
        json={
            "section": "business",
            "changes": {"business_definition": "Q03 修订版业务口径"},
            "expected_content_version": rev_doc["revision"]["content_version"],
        },
    )
    assert edit.status_code == 200, edit.text
    db.expire_all()
    rows = [db.get(Requirement, req.id), db.get(Requirement, req2.id)]
    batched = batch_document_contents(db, project.id, rows)
    for row in rows:
        expected = jsonable_encoder(document_content(db, row))
        actual = jsonable_encoder(batched[row.id])
        assert content_digest(actual) == content_digest(expected)
        assert actual == expected


def test_dashboard_select_count_is_bounded_and_pagination_reaches_item_201(snapshot_api) -> None:
    client, db, project, _, req, _ = snapshot_api
    pid = project.id
    scope = dict(req.scope_json)
    engine = db.get_bind()
    select_counts: dict[int, int] = {}
    events: list[str] = []

    def _on_sql(conn, cursor, stmt, params, ctx, many):
        if stmt.lstrip().upper().startswith("SELECT"):
            events.append(stmt)

    event.listen(engine, "before_cursor_execute", _on_sql)
    try:
        prev = 1
        for n in (1, 10, 50, 201):
            if n > prev:
                db.add_all(
                    Requirement(name=f"合成任务 {i}", project_id=pid, version=1, scope_json=dict(scope))
                    for i in range(prev + 1, n + 1)
                )
                db.commit()
                prev = n
            db.expunge_all()
            events.clear()
            board = build_delivery_status(db, pid)
            select_counts[n] = len(events)
            assert board["total_count"] == n
            assert board["requirement_count"] == min(n, 200)
            assert board["truncated"] is (n > 200)
            assert board["has_more"] is (n > 200)
            assert board["summary"]["no_snapshot"] == n
    finally:
        event.remove(engine, "before_cursor_execute", _on_sql)

    # 201 items MUST NOT scale linearly (target <= 2x of 10 items)
    assert select_counts[201] <= select_counts[10] * 2
    assert select_counts[201] <= 30

    # Verify HTTP pagination reaches item #201 with zero duplicates/omissions & full summary parity
    seen_ids: list[int] = []
    offset = 0
    full_summary = None
    while True:
        resp = client.get(f"/projects/{pid}/requirements-status", params={"limit": 50, "offset": offset})
        assert resp.status_code == 200, resp.text
        page = resp.json()
        assert page["total_count"] == 201
        if full_summary is None:
            full_summary = page["summary"]
        else:
            assert page["summary"] == full_summary
        seen_ids.extend(item["requirement_id"] for item in page["items"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            assert page["truncated"] is False
            break
        assert page["next_offset"] == offset + len(page["items"])
        offset = page["next_offset"]

    assert len(seen_ids) == 201
    assert len(set(seen_ids)) == 201

    # Direct jump to page 2 with default limit=200 reaches item #201 cleanly
    p2 = client.get(f"/projects/{pid}/requirements-status", params={"limit": 200, "offset": 200}).json()
    assert p2["requirement_count"] == 1
    assert p2["total_count"] == 201
    assert p2["has_more"] is False
    assert p2["items"][0]["name"] == "合成任务 201"
