import pytest

from config import TestConfig
from library import create_app
from library.extensions import db


@pytest.fixture()
def client():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.drop_all()


def test_health(client):
    assert client.get('/health').get_json() == {'status': 'ok'}


def test_a_missing_book_is_a_json_404(client):
    res = client.get('/api/books/999')
    assert res.status_code == 404
    assert res.get_json() == {'error': 'Not found'}


def test_loans_need_a_signed_in_user(client):
    res = client.get('/api/loans')
    assert res.status_code == 401
    assert res.get_json() == {'error': 'Login required'}


def test_register_and_validation(client):
    res = client.post('/api/users', json={'email': 'Reader@Example.test', 'name': 'Reader',
                                          'password': 'long enough'})
    assert res.status_code == 201
    assert client.post('/api/users', json={'email': 'x'}).status_code == 422
