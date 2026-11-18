from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_create_and_get_a_note():
    created = client.post("/api/notes", json={"title": "Buy milk", "body": "2 litres"})
    assert created.status_code == 201
    note = created.json()
    assert note["title"] == "Buy milk"
    assert client.get(f"/api/notes/{note['id']}").json() == note


def test_a_note_needs_a_title():
    assert client.post("/api/notes", json={"body": "no title"}).status_code == 422


def test_a_missing_note_is_404():
    assert client.get("/api/notes/999999").status_code == 404


def test_search_by_title():
    client.post("/api/notes", json={"title": "Call the bank"})
    found = client.get("/api/notes", params={"q": "bank"}).json()
    assert [n["title"] for n in found] == ["Call the bank"]
