import os
os.environ["NEXORA_ENV"] = "development"
os.environ["PROVIDER"] = "disabled"
os.environ["HOST_AGENT_SHARED_SECRET"] = "test-host-secret-at-least-32-characters-long"
os.environ["HOST_AGENT_ENROLLMENT_TOKEN"] = "test-enrollment-token-at-least-32-characters"
os.environ["DATABASE_URL"] = "sqlite://"

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from nexora.db import Base
from nexora.api import app
from nexora.models import Tenant, APIKey
from nexora.security import hash_password, issue_api_key
from fastapi.testclient import TestClient


class TestOnlyProvider:
    """A test double; not packaged in the application or selectable by configuration."""
    def __init__(self): self.instances = {}
    def provision(self, vm_id, image, vcpus, memory_mib, disk_bytes):
        self.instances[vm_id] = {"status": "stopped", "disk_bytes": disk_bytes}
        return vm_id
    def start(self, provider_id, runtime_seconds=None): self.instances[provider_id]["status"] = "running"; return self.inspect(provider_id)
    def stop(self, provider_id): self.instances[provider_id]["status"] = "stopped"; return self.inspect(provider_id)
    def delete(self, provider_id, remove_volume=False): self.instances.pop(provider_id, None); return {"deleted": True}
    def inspect(self, provider_id): return dict(self.instances[provider_id])


@pytest.fixture
def db_engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)


@pytest.fixture
def db(db_engine):
    session = sessionmaker(bind=db_engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.fixture
def client(db_engine, monkeypatch):
    from nexora import api
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    def override_db():
        session = session_factory()
        try: yield session
        finally: session.close()
    app.dependency_overrides[api.get_db] = override_db
    api.provider = TestOnlyProvider()
    monkeypatch.setattr(api, "get_provider", lambda _settings: api.provider)
    with TestClient(app) as test_client: yield test_client
    app.dependency_overrides.clear()
    api.provider = None


@pytest.fixture
def tenant_key(db):
    tenant = Tenant(name="Tenant One", email="one@example.test", password_hash=hash_password("long-test-password-123"))
    db.add(tenant); db.flush()
    raw, digest = issue_api_key()
    db.add(APIKey(tenant_id=tenant.id, key_hash=digest, prefix=raw[:16])); db.commit()
    return tenant, raw
