from conftest import DASH, WORKER


def register(client, **extra):
    body = {"node_id": "pc", "hardware": {}, **extra}
    return client.post("/nodes/register", json=body, headers=WORKER)


def test_roles_declared_kept_replaced_and_patched(client):
    declared = register(client, roles=["writer", "coder", "coder"])
    assert declared.json()["roles"] == ["coder", "writer"]
    assert register(client).json()["roles"] == ["coder", "writer"]  # omitted: kept
    assert register(client, roles=None).json()["roles"] == ["coder", "writer"]
    patched = client.patch("/nodes/pc/roles", json={"roles": ["critic"]}, headers=DASH)
    assert patched.json()["roles"] == ["critic"]
    assert register(client, roles=[]).json()["roles"] == []


def test_bad_roles_and_auth(client):
    register(client)
    for bad in ("../x", "A", "nul", ""):
        response = client.patch("/nodes/pc/roles", json={"roles": [bad]}, headers=DASH)
        assert response.status_code == 422
    empty = {"roles": []}
    assert client.patch("/nodes/pc/roles", json=empty, headers=WORKER).status_code == 403
    assert client.patch("/nodes/no/roles", json=empty, headers=DASH).status_code == 404
    assert client.get("/nodes", headers=WORKER).status_code == 403
    assert client.get("/nodes").status_code == 401


def test_online_follows_ttl(client, app):
    register(client)
    assert client.get("/nodes", headers=DASH).json()[0]["online"] is True
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE nodes SET last_seen = last_seen - 61")
    assert client.get("/nodes", headers=DASH).json()[0]["online"] is False
