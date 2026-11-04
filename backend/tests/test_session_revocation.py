import pytest

from app.core.security import create_access_token, decode_access_token, hash_password
from app.main import seed_super_admin
from app.models.user import User
from app.utils.enums import UserRole, UserStatus


def make_user(client, db, status=UserStatus.ACTIVE):
    user = User(username='session_test', email='session@test.com',
                full_name='Session Test', hashed_password=hash_password('oldpass123'),
                role=UserRole.USER, status=status)
    db.add(user)
    db.commit()
    return user


def login(client, password='oldpass123'):
    response = client.post('/api/v1/auth/login', json={
        'username': 'session_test', 'password': password, 'remember_me': True})
    assert response.status_code == 200
    return response.json()['data']['access_token']


def headers(token):
    return {'Authorization': 'Bearer ' + token}


@pytest.mark.parametrize('operation', ['change', 'reset'])
def test_password_change_and_reset_revoke_all_existing_tokens(client, db, auth_headers, operation):
    user = make_user(client, db)
    tokens = [login(client), create_access_token({'sub': str(user.id)})]
    assert decode_access_token(tokens[0])['tv'] == 0
    for token in tokens:
        assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200
    if operation == 'change':
        response = client.put('/api/v1/auth/password', headers=headers(tokens[0]),
                              json={'old_password': 'oldpass123', 'new_password': 'newpass456'})
    else:
        response = client.put(f'/api/v1/users/{user.id}/reset-password', headers=auth_headers,
                              json={'new_password': 'newpass456'})
    assert response.status_code == 200
    for token in tokens:
        for route in ['/api/v1/auth/me', '/api/v1/assets']:
            assert client.get(route, headers=headers(token)).status_code == 401
    fresh = login(client, 'newpass456')
    assert decode_access_token(fresh)['tv'] == 1
    assert client.get('/api/v1/assets', headers=headers(fresh)).status_code == 200
    # A second successful change must revoke the replacement session as well.
    assert client.put('/api/v1/auth/password', headers=headers(fresh), json={
        'old_password': 'newpass456', 'new_password': 'thirdpass789'}).status_code == 200
    assert client.get('/api/v1/auth/me', headers=headers(fresh)).status_code == 401
    assert decode_access_token(login(client, 'thirdpass789'))['tv'] == 2


@pytest.mark.parametrize('old,new', [('wrongpass', 'newpass456'), ('oldpass123', 'short')])
def test_failed_password_change_does_not_revoke_session(client, db, old, new):
    make_user(client, db)
    token = login(client)
    assert client.put('/api/v1/auth/password', headers=headers(token), json={
        'old_password': old, 'new_password': new}).status_code == 400
    assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200


def test_disabled_account_rejects_tokens_even_after_reactivation(client, db, auth_headers):
    user = make_user(client, db)
    tokens = [login(client), create_access_token({'sub': str(user.id)})]
    for state in ['DISABLED', 'ACTIVE']:
        assert client.put(f'/api/v1/users/{user.id}/status', headers=auth_headers,
                          json={'status': state}).status_code == 200
        for token in tokens:
            assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 401
            assert client.put('/api/v1/auth/preferences/email', headers=headers(token),
                              json={'email_notifications_enabled': False}).status_code == 401
        if state == 'DISABLED':
            assert client.post('/api/v1/auth/login', json={
                'username': user.username, 'password': 'oldpass123'}).status_code == 403
    assert client.get('/api/v1/auth/me', headers=headers(login(client))).status_code == 200


def test_preexisting_disabled_account_and_seed_stay_disabled(client, db, monkeypatch):
    from app.core.config import settings
    user = make_user(client, db, UserStatus.DISABLED)
    user.username = settings.SUPER_ADMIN_USERNAME
    user.email = settings.SUPER_ADMIN_EMAIL
    user.role = UserRole.SUPER_ADMIN
    db.commit()
    before_hash = user.hashed_password
    # Simulate service startup against an already disabled, version-zero account.
    from tests.conftest import TestSession
    monkeypatch.setattr('app.main.SessionLocal', TestSession)
    seed_super_admin()
    db.refresh(user)
    assert user.status == UserStatus.DISABLED
    assert user.hashed_password == before_hash
    assert user.token_version == 0
    token = create_access_token({'sub': str(user.id)})
    assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 401


def test_pending_user_can_still_view_approval_status(client, db):
    make_user(client, db, UserStatus.PENDING)
    token = login(client)
    assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200
    assert client.get('/api/v1/assets', headers=headers(token)).status_code == 403


@pytest.mark.parametrize('version', [-1, 1, '0', None, True])
def test_invalid_token_version_is_rejected(client, db, version):
    user = make_user(client, db)
    token = create_access_token({'sub': str(user.id), 'tv': version})
    assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 401
