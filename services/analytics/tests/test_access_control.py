"""Users must never read or change each other's records, and roles must be enforced."""

from __future__ import annotations

A, B = "alice@example.com", "bob@example.com"


def test_watchlist_is_private(h):
    ha, hb = h.user(A), h.user(B)
    item = h.client.post("/api/v1/me/watchlist", headers=ha, json={"symbol": "msx:bkmb", "note": "bank"}).json()
    assert item["symbol"] == "MSX:BKMB"

    assert h.client.get("/api/v1/me/watchlist", headers=hb).json() == []
    # Bob tries to delete Alice's item by its id: indistinguishable from a missing id
    r = h.client.delete(f"/api/v1/me/watchlist/{item['id']}", headers=hb)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    missing = h.client.delete("/api/v1/me/watchlist/" + "0" * 32, headers=hb)
    assert missing.status_code == 404 and missing.json()["error"]["message"] == r.json()["error"]["message"]
    # Alice's item is untouched
    assert [w["id"] for w in h.client.get("/api/v1/me/watchlist", headers=ha).json()] == [item["id"]]


def test_alerts_are_private(h):
    ha, hb = h.user(A), h.user(B)
    alert = h.client.post(
        "/api/v1/me/alerts", headers=ha, json={"symbol": "FX:EURUSD", "condition": "above", "threshold": "1.1050"}
    ).json()
    assert alert["threshold"] == "1.1050"  # exact decimal round-trip
    assert h.client.get("/api/v1/me/alerts", headers=hb).json() == []
    assert h.client.delete(f"/api/v1/me/alerts/{alert['id']}", headers=hb).status_code == 404
    assert len(h.client.get("/api/v1/me/alerts", headers=ha).json()) == 1


def test_settings_are_private(h):
    ha, hb = h.user(A), h.user(B)
    h.client.patch("/api/v1/me/settings", headers=ha, json={"display_name": "Alice", "base_currency": "omr"})
    assert h.client.get("/api/v1/me/settings", headers=hb).json()["display_name"] is None
    s = h.client.get("/api/v1/me/settings", headers=ha).json()
    assert s["display_name"] == "Alice" and s["base_currency"] == "OMR"


def test_sessions_of_other_users_cannot_be_revoked(h):
    ha, hb = h.user(A), h.user(B)
    a_session = h.client.get("/api/v1/auth/sessions", headers=ha).json()[0]["id"]
    assert h.client.delete(f"/api/v1/auth/sessions/{a_session}", headers=hb).status_code == 404
    assert h.client.get("/api/v1/me", headers=ha).status_code == 200


def test_every_private_endpoint_requires_auth(h):
    for method, path in [
        ("get", "/api/v1/me"),
        ("get", "/api/v1/me/settings"),
        ("patch", "/api/v1/me/settings"),
        ("get", "/api/v1/me/watchlist"),
        ("post", "/api/v1/me/watchlist"),
        ("get", "/api/v1/me/alerts"),
        ("post", "/api/v1/me/alerts"),
        ("get", "/api/v1/auth/sessions"),
        ("post", "/api/v1/auth/logout"),
        ("post", "/api/v1/auth/mfa/setup"),
        ("get", "/api/v1/admin/users"),
        ("get", "/api/v1/admin/audit"),
    ]:
        r = getattr(h.client, method)(path, json={}) if method in ("post", "patch") else h.client.get(path)
        assert r.status_code == 401, (method, path, r.status_code)


def test_admin_endpoints_need_admin_role(h):
    ha, hb = h.user(A), h.user(B)
    assert h.client.get("/api/v1/admin/users", headers=hb).status_code == 403
    assert h.client.get("/api/v1/admin/audit", headers=hb).status_code == 403
    h.make_admin(A)
    users = h.client.get("/api/v1/admin/users", headers=ha).json()
    assert {u["email"] for u in users} == {A, B}
    assert all("password_hash" not in u and "mfa_secret_enc" not in u for u in users)


def test_user_cannot_promote_self_and_admin_role_changes_are_audited(h):
    ha, hb = h.user(A), h.user(B)
    me_b = h.client.get("/api/v1/me", headers=hb).json()
    assert (
        h.client.patch(f"/api/v1/admin/users/{me_b['id']}/role", headers=hb, json={"role": "admin"}).status_code == 403
    )
    h.make_admin(A)
    r = h.client.patch(f"/api/v1/admin/users/{me_b['id']}/role", headers=ha, json={"role": "admin"})
    assert r.status_code == 200 and r.json()["role"] == "admin"
    events = h.client.get("/api/v1/admin/audit?event=user.role_changed", headers=ha).json()
    assert events and events[0]["details"] == {"old": "user", "new": "admin"}
    # an admin cannot remove their own admin role (avoids locking everyone out)
    me_a = h.client.get("/api/v1/me", headers=ha).json()
    assert (
        h.client.patch(f"/api/v1/admin/users/{me_a['id']}/role", headers=ha, json={"role": "user"}).status_code == 409
    )


def test_input_validation_on_user_data(h):
    ha = h.user(A)
    for bad in ["", "BKMB", "MSX:", "MSX:BK MB", "<script>:x", "A" * 50 + ":B"]:
        r = h.client.post("/api/v1/me/watchlist", headers=ha, json={"symbol": bad})
        assert r.status_code == 422, bad
    for bad in ["0", "-1", "abc", "NaN", "Infinity", "1e999"]:
        r = h.client.post(
            "/api/v1/me/alerts", headers=ha, json={"symbol": "FX:EURUSD", "condition": "above", "threshold": bad}
        )
        assert r.status_code == 422, bad
    r = h.client.post(
        "/api/v1/me/alerts", headers=ha, json={"symbol": "FX:EURUSD", "condition": "sideways", "threshold": "1"}
    )
    assert r.status_code == 422
    assert h.client.patch("/api/v1/me/settings", headers=ha, json={"timezone": "Mars/Base"}).status_code == 422


def test_duplicate_watchlist_symbol_is_409_and_keeps_request_consistent(h):
    ha = h.user(A)
    assert h.client.post("/api/v1/me/watchlist", headers=ha, json={"symbol": "MSX:BKMB"}).status_code == 201
    r = h.client.post("/api/v1/me/watchlist", headers=ha, json={"symbol": "MSX:BKMB"})
    assert r.status_code == 409
    assert len(h.client.get("/api/v1/me/watchlist", headers=ha).json()) == 1
