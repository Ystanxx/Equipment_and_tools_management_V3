import uuid

import pytest
from alembic import command
from sqlalchemy import text

from app.core.schema import assert_schema_current, migration_config
from tests.conftest import engine


def test_session_migration_preserves_existing_users_and_passwords():
    if not (engine.url.database or '').startswith('equipment_review_'):
        pytest.skip('Requires disposable migration database')
    with engine.begin() as connection:
        connection.execute(text('DROP SCHEMA public CASCADE'))
        connection.execute(text('CREATE SCHEMA public'))
    command.upgrade(migration_config(), 'f37c8b5d0213')
    user_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,username,email,hashed_password,full_name,role,status,email_notifications_enabled,created_at,updated_at) VALUES (:id,'admin','admin@example.test','unchanged-hash','Existing Admin','SUPER_ADMIN','DISABLED',true,now(),now())"), {'id': user_id})
        before = dict(connection.execute(text('SELECT * FROM users WHERE id=:id'), {'id': user_id}).mappings().one())
    command.upgrade(migration_config(), 'head')
    with engine.connect() as connection:
        assert_schema_current(connection)
        after = dict(connection.execute(text('SELECT * FROM users WHERE id=:id'), {'id': user_id}).mappings().one())
    assert after.pop('token_version') == 0
    assert after == before
    command.downgrade(migration_config(), 'f37c8b5d0213')
    with engine.connect() as connection:
        assert dict(connection.execute(text('SELECT * FROM users WHERE id=:id'), {'id': user_id}).mappings().one()) == before
    command.upgrade(migration_config(), 'head')
