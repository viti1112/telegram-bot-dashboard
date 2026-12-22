from __future__ import annotations

import uuid
from datetime import date, timedelta

from conftest import csrf_from, sign_in
from fastapi.testclient import TestClient


def create_contact(client: TestClient, token: str, **fields) -> int:
    data = {"csrf_token": token, "name": "Анна Петрова", **fields}
    response = client.post("/app/contacts", data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def create_manager(client: TestClient, token: str) -> None:
    response = client.post(
        "/app/team",
        data={
            "csrf_token": token,
            "username": "manager",
            "name": "Manager",
            "password": "manager-password-1",
            "role": "manager",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text


def lead_payload(**overrides) -> dict:
    values = {
        "lead_id": str(uuid.uuid4()),
        "bot_id": "bot-a",
        "name": "Ivan",
        "telegram_username": "@ivan_test",
        "message": "Need a quote",
        "consent": True,
    }
    return {**values, **overrides}


def post_lead(client: TestClient, payload: dict, token: str = "a" * 48):
    return client.post(
        "/api/leads", json=payload, headers={"Authorization": f"Bearer {token}"}
    )


def test_every_crm_page_requires_login(client: TestClient):
    for path in (
        "/app",
        "/app/contacts",
        "/app/deals",
        "/app/tasks",
        "/app/team",
        "/app/analytics",
        "/app/contacts.csv",
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303, path
        assert response.headers["location"] == "/login"


def test_contact_lifecycle_search_and_notes(client: TestClient):
    token = sign_in(client)
    contact_id = create_contact(client, token, company="Ромашка", tags="vip")

    assert "Анна Петрова" in client.get("/app/contacts?q=ромаш").text
    assert "Анна Петрова" not in client.get("/app/contacts?q=absent").text

    client.post(
        f"/app/contacts/{contact_id}/notes",
        data={"csrf_token": token, "kind": "call", "body": "Перезвонить в пятницу"},
    )
    assert "Перезвонить в пятницу" in client.get(f"/app/contacts/{contact_id}").text

    client.post(
        f"/app/contacts/{contact_id}",
        data={"csrf_token": token, "name": "Анна Иванова"},
    )
    assert "Анна Иванова" in client.get(f"/app/contacts/{contact_id}").text


def test_post_without_csrf_token_is_rejected(client: TestClient):
    sign_in(client)
    response = client.post("/app/contacts", data={"name": "Mallory"})
    assert response.status_code == 403
    assert "Mallory" not in client.get("/app/contacts").text


def test_invalid_contact_is_not_saved(client: TestClient):
    token = sign_in(client)
    response = client.post(
        "/app/contacts",
        data={"csrf_token": token, "name": "", "email": "not-an-email"},
    )
    assert response.status_code == 400


def test_user_text_is_escaped(client: TestClient):
    token = sign_in(client)
    contact_id = create_contact(client, token, name="<script>alert(1)</script>")
    assert "<script>alert" not in client.get(f"/app/contacts/{contact_id}").text


def test_deal_pipeline_and_overview_totals(client: TestClient):
    token = sign_in(client)
    contact_id = create_contact(client, token)
    response = client.post(
        "/app/deals",
        data={
            "csrf_token": token,
            "title": "Website redesign",
            "contact_id": contact_id,
            "amount": "1500,50",
            "currency": "EUR",
            "stage": "new",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    deal_url = response.headers["location"]
    assert "1 500.50 EUR" in client.get("/app").text

    client.post(f"{deal_url}/stage", data={"csrf_token": token, "stage": "won"})
    board = client.get("/app/deals").text
    assert "Website redesign" in board
    assert "1 500.50 EUR" not in client.get("/app").text

    bad = client.post(f"{deal_url}/stage", data={"csrf_token": token, "stage": "x"})
    assert bad.status_code == 400


def test_deal_rejects_bad_amount_and_unknown_contact(client: TestClient):
    token = sign_in(client)
    base = {"csrf_token": token, "title": "T", "currency": "EUR", "stage": "new"}
    for extra in ({"amount": "-5"}, {"amount": "NaN"}, {"contact_id": "999"}):
        assert client.post("/app/deals", data={**base, **extra}).status_code == 400


def test_tasks_can_be_completed_and_show_as_overdue(client: TestClient):
    token = sign_in(client)
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    client.post(
        "/app/tasks",
        data={"csrf_token": token, "title": "Send offer", "due_date": yesterday},
    )
    page = client.get("/app/tasks").text
    assert "Send offer" in page
    assert "is-overdue" in page

    task_id = page.split('action="/app/tasks/')[1].split("/")[0]
    client.post(f"/app/tasks/{task_id}/toggle", data={"csrf_token": token})
    assert "Send offer" not in client.get("/app/tasks").text
    assert "Send offer" in client.get("/app/tasks?show=done").text


def test_manager_cannot_manage_team_or_delete_contacts(client: TestClient):
    token = sign_in(client)
    contact_id = create_contact(client, token)
    create_manager(client, token)
    client.post("/logout", data={"csrf_token": token})

    manager_token = sign_in(client, "manager", "manager-password-1")
    assert client.get("/app/team").status_code == 403
    denied = client.post(
        f"/app/contacts/{contact_id}/delete", data={"csrf_token": manager_token}
    )
    assert denied.status_code == 403
    assert client.get(f"/app/contacts/{contact_id}").status_code == 200


def test_admin_can_delete_contact_with_related_records(client: TestClient):
    token = sign_in(client)
    contact_id = create_contact(client, token)
    client.post(
        "/app/tasks",
        data={"csrf_token": token, "title": "Linked", "contact_id": contact_id},
    )
    client.post(f"/app/contacts/{contact_id}/delete", data={"csrf_token": token})
    assert client.get(f"/app/contacts/{contact_id}").status_code == 404
    assert "Linked" not in client.get("/app/tasks").text


def test_deactivated_user_loses_access_immediately(client: TestClient):
    token = sign_in(client)
    create_manager(client, token)
    other = TestClient(client.app)
    sign_in(other, "manager", "manager-password-1")

    client.post(
        "/app/team/2", data={"csrf_token": token, "role": "manager", "name": "M"}
    )
    assert other.get("/app", follow_redirects=False).status_code == 303


def test_last_admin_cannot_be_disabled(client: TestClient):
    token = sign_in(client)
    response = client.post(
        "/app/team/1", data={"csrf_token": token, "role": "manager", "name": "A"}
    )
    assert response.status_code == 400
    assert client.get("/app/team").status_code == 200


def test_logout_revokes_a_copied_session_cookie(client: TestClient):
    token = sign_in(client)
    stolen = client.cookies.get("dashboard_session")
    client.post("/logout", data={"csrf_token": token})
    client.cookies.set("dashboard_session", stolen)
    assert client.get("/app", follow_redirects=False).status_code == 303


def test_bot_lead_creates_one_contact_and_is_idempotent(client: TestClient):
    payload = lead_payload()
    assert post_lead(client, payload).status_code == 202
    assert post_lead(client, payload).status_code == 202
    assert post_lead(client, lead_payload(message="Second")).status_code == 202

    sign_in(client)
    listing = client.get("/app/contacts").text
    assert listing.count(">Ivan</a>") == 1
    detail = client.get("/app/contacts/1").text
    assert detail.count("Need a quote") == 1
    assert "Second" in detail


def test_bot_lead_requires_token_consent_and_contact_method(client: TestClient):
    assert post_lead(client, lead_payload(), token="wrong").status_code == 401
    assert post_lead(client, lead_payload(consent=False)).status_code == 422
    assert post_lead(client, lead_payload(telegram_username="")).status_code == 422


def test_csv_export_neutralises_spreadsheet_formulas(client: TestClient):
    token = sign_in(client)
    create_contact(client, token, name="=HYPERLINK(1)")
    response = client.get("/app/contacts.csv")
    assert response.headers["content-type"].startswith("text/csv")
    assert "'=HYPERLINK(1)" in response.text


def test_interface_switches_to_russian(client: TestClient):
    sign_in(client)
    client.get("/language/ru?next=/app")
    assert "Контакты" in client.get("/app").text
    away = client.get(
        "/language/en?next=//evil.example", follow_redirects=False
    )
    assert away.headers["location"] == "/"


def test_malformed_input_never_causes_server_errors(client: TestClient):
    body = {"event_id": str(uuid.uuid4()), "bot_id": "bot-a", "event_type": "heartbeat"}
    bearer = client.post(
        "/api/events", json=body, headers={"Authorization": b"Bearer \xe9"}
    )
    assert bearer.status_code == 401

    client.get("/login")
    csrf = client.post(
        "/login", data={"username": "a", "password": "b", "csrf_token": "é"}
    )
    assert csrf.status_code == 400

    body["occurred_at"] = "0001-01-01T00:00:00+14:00"
    overflow = client.post(
        "/api/events", json=body, headers={"Authorization": "Bearer " + "a" * 48}
    )
    assert overflow.status_code == 422


def test_oversized_request_is_rejected(client: TestClient):
    response = client.post(
        "/api/events",
        content=b"x" * 100_000,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_private_pages_send_security_headers(client: TestClient):
    response = client.get("/login")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-robots-tag"] == "noindex, nofollow"
    assert csrf_from(response.text)


def test_nul_bytes_are_stripped_from_all_input(client: TestClient):
    # PostgreSQL rejects NUL in text, so it must never reach the database.
    assert post_lead(client, lead_payload(name="Iv\x00an")).status_code == 202
    client.get("/login")
    token = client.cookies.get("login_csrf")
    login = client.post(
        "/login",
        data={"username": "ad\x00min", "password": "x", "csrf_token": token},
    )
    assert login.status_code == 401
    sign_in(client)
    listing = client.get("/app/contacts?q=iv%00an").text
    assert ">Ivan</a>" in listing
    assert "\x00" not in listing


def test_lead_matching_ignores_case_and_keeps_submitted_details(client: TestClient):
    token = sign_in(client)
    create_contact(client, token, email="Anna@Example.com")
    payload = lead_payload(
        telegram_username="anna_new", email="anna@example.COM", company="Acme"
    )
    assert post_lead(client, payload).status_code == 202

    assert client.get("/app/contacts/2").status_code == 404
    history = client.get("/app/contacts/1").text
    assert "Acme" in history
    assert "@anna_new" in history
    assert "не подтверждено" in history


def test_editing_a_deal_keeps_an_old_contact(client: TestClient, monkeypatch):
    import app.routes.deals as deals_module

    monkeypatch.setattr(deals_module, "CONTACT_CHOICES", 1)
    token = sign_in(client)
    old_id = create_contact(client, token, name="Old Contact")
    create_contact(client, token, name="New Contact")
    deal = client.post(
        "/app/deals",
        data={"csrf_token": token, "title": "D", "contact_id": old_id},
        follow_redirects=False,
    )
    page = client.get(deal.headers["location"]).text
    assert f'<option value="{old_id}" selected>Old Contact' in page


def test_board_totals_include_deals_beyond_the_card_limit(
    client: TestClient, monkeypatch
):
    import app.routes.deals as deals_module

    monkeypatch.setattr(deals_module, "BOARD_LIMIT", 1)
    token = sign_in(client)
    for amount in ("100", "200"):
        client.post(
            "/app/deals",
            data={"csrf_token": token, "title": amount, "amount": amount},
        )
    assert "300.00 EUR" in client.get("/app/deals").text
