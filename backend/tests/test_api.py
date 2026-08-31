"""HTTP surface: the endpoints the frontend actually calls."""

from __future__ import annotations

import io

from app.api.deps import AppContext

CSV = b"roll_number,name\n" + b"".join(
    f"DA26M{i:03d},Student {i}\n".encode() for i in range(1, 21)
)


def test_health(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["offline"] is True
    assert "asr" in body


def test_system_info_reports_platform_and_models(client) -> None:
    body = client.get("/api/system/info").json()
    assert "platform" in body
    assert any(m["recommended"] for m in body["models"])
    assert body["privacy"]["store_raw_audio"] is False


def test_import_roster_then_run_a_session(client) -> None:
    upload = client.post(
        "/api/roster/import",
        files={"file": ("roster.csv", io.BytesIO(CSV), "text/csv")},
        params={"name": "API Class"},
    )
    assert upload.status_code == 200
    imported = upload.json()
    assert imported["imported"] == 20
    group_id = imported["roster_group_id"]

    profile = client.get(f"/api/roster/{group_id}/profile").json()
    assert profile["pattern"] == "LLDDLDDD"

    created = client.post(
        "/api/sessions",
        json={"name": "Lecture 1", "roster_group_id": group_id, "notes": ""},
    )
    assert created.status_code == 200
    session_id = created.json()["id"]

    recognised = client.post(
        "/api/recognize/text",
        json={"transcript": "D A two six M zero zero seven", "session_id": session_id},
    ).json()
    assert recognised["candidate"]["roll_number"] == "DA26M007"
    assert recognised["marked"] is True

    summary = client.get(f"/api/sessions/{session_id}").json()
    assert summary["present"] == 1

    # Duplicate speech must not double-mark.
    again = client.post(
        "/api/recognize/text",
        json={"transcript": "DA26M007", "session_id": session_id},
    ).json()
    assert again["marked"] is False
    assert again["already_present"] is True

    # Manual entry.
    manual = client.post(
        "/api/attendance/manual",
        json={"roll_number": "da26m009", "session_id": session_id},
    ).json()
    assert manual["marked"] is True

    # Undo.
    undo = client.post("/api/attendance/undo", params={"session_id": session_id}).json()
    assert undo["ok"] is True
    assert undo["roll_number"] == "DA26M009"

    # Export.
    csv_export = client.get(
        f"/api/sessions/{session_id}/export", params={"fmt": "csv"}
    )
    assert csv_export.status_code == 200
    assert "attachment" in csv_export.headers["content-disposition"]
    assert b"DA26M007" in csv_export.content

    xlsx_export = client.get(
        f"/api/sessions/{session_id}/export", params={"fmt": "xlsx"}
    )
    assert xlsx_export.status_code == 200


def test_manual_entry_rejects_unknown_roll(client) -> None:
    upload = client.post(
        "/api/roster/import",
        files={"file": ("roster.csv", io.BytesIO(CSV), "text/csv")},
    ).json()
    session_id = client.post(
        "/api/sessions",
        json={"name": "S", "roster_group_id": upload["roster_group_id"], "notes": ""},
    ).json()["id"]

    response = client.post(
        "/api/attendance/manual",
        json={"roll_number": "ZZ99Z999", "session_id": session_id},
    )
    assert response.status_code == 400
    assert "not on this roster" in response.json()["detail"]


def test_settings_patch_persists(client, ctx: AppContext) -> None:
    response = client.patch(
        "/api/settings", json={"auto_confirm_threshold": 0.99, "min_margin": 0.4}
    )
    assert response.status_code == 200
    assert response.json()["settings"]["auto_confirm_threshold"] == 0.99
    assert ctx.settings.auto_confirm_threshold == 0.99
    assert ctx.settings_repo.all()["auto_confirm_threshold"] == 0.99


def test_reset_session(client) -> None:
    upload = client.post(
        "/api/roster/import",
        files={"file": ("roster.csv", io.BytesIO(CSV), "text/csv")},
    ).json()
    session_id = client.post(
        "/api/sessions",
        json={"name": "S", "roster_group_id": upload["roster_group_id"], "notes": ""},
    ).json()["id"]

    client.post("/api/recognize/text", json={"transcript": "DA26M001", "session_id": session_id})
    assert client.get(f"/api/sessions/{session_id}").json()["present"] == 1

    cleared = client.post(f"/api/sessions/{session_id}/reset").json()
    assert cleared["cleared"] == 1
    assert client.get(f"/api/sessions/{session_id}").json()["present"] == 0


def test_unknown_session_is_404(client) -> None:
    assert client.get("/api/sessions/99999").status_code == 404


def test_personalization_status(client) -> None:
    body = client.get("/api/personalization/status").json()
    assert body["enabled"] is True
    assert body["corrections"] == 0
