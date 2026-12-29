import hashlib
import json
import secrets
from datetime import datetime, timezone

from nexora import api
from nexora.config import settings
from nexora.models import Host, HostCommand, VM, VMEvent


def _auth(raw_key):
    return {"Authorization": f"Bearer {raw_key}"}


def _host_auth(secret):
    return {"Authorization": f"Bearer {secret}"}


def _create_vm(db, tenant, **overrides):
    values = dict(
        tenant_id=tenant.id,
        name="lifecycle-vm",
        image="ubuntu-26.10",
        state="stopped",
        vcpus=2,
        memory_mib=2048,
        disk_bytes=1000,
    )
    values.update(overrides)
    vm = VM(**values)
    db.add(vm)
    db.commit()
    return vm


def test_delete_vm_tears_down_provider_and_releases_host_reservation(client, db, tenant_key):
    tenant, raw = tenant_key
    host = Host(
        name="delete-host",
        status="online",
        cpu_total=8,
        memory_total_mib=16384,
        memory_available_mib=8192,
        memory_reserved_mib=2048,
        vcpus_reserved=2,
        disk_total_bytes=100 * 1024**3,
        disk_available_bytes=50 * 1024**3,
        disk_reserved_bytes=1000,
        last_seen_at=datetime.now(timezone.utc),
    )
    db.add(host)
    db.flush()
    vm = _create_vm(
        db,
        tenant,
        host_id=host.id,
        provider_id=f"{host.id}:{host.id}",
    )

    response = client.delete(f"/v1/vms/{vm.id}", headers=_auth(raw))

    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] is True
    assert body["secure_erasure"] is False
    db.expire_all()
    refreshed = db.get(VM, vm.id)
    assert refreshed.state == "deleted"
    assert refreshed.deleted_at is not None
    host = db.get(Host, host.id)
    assert host.vcpus_reserved == 0
    assert host.memory_reserved_mib == 0
    assert host.disk_reserved_bytes == 0
    assert client.delete(f"/v1/vms/{vm.id}", headers=_auth(raw)).status_code == 404


def test_delete_vm_refuses_secure_volume_deletion(client, db, tenant_key):
    tenant, raw = tenant_key
    vm = _create_vm(db, tenant, provider_id="host:vm")

    response = client.delete(f"/v1/vms/{vm.id}?remove_volume=true", headers=_auth(raw))

    assert response.status_code == 409
    assert "Secure volume deletion is unavailable" in response.json()["detail"]
    db.expire_all()
    assert db.get(VM, vm.id).deleted_at is None


def test_delete_failed_vm_without_host_allocation_is_allowed(client, db, tenant_key):
    tenant, raw = tenant_key
    vm = _create_vm(db, tenant, state="failed", provider_id=None)

    response = client.delete(f"/v1/vms/{vm.id}", headers=_auth(raw))

    assert response.status_code == 200
    db.expire_all()
    assert db.get(VM, vm.id).state == "deleted"


def test_delete_provisioning_vm_is_rejected(client, db, tenant_key):
    tenant, raw = tenant_key
    vm = _create_vm(db, tenant, state="provisioning", provider_id=None)

    response = client.delete(f"/v1/vms/{vm.id}", headers=_auth(raw))

    assert response.status_code == 409


def test_usage_endpoint_uses_shared_threshold_validation(client, db, tenant_key, monkeypatch):
    import dataclasses
    tenant, raw = tenant_key
    monkeypatch.setattr(api, "settings", dataclasses.replace(api.settings, provider="remote"))
    vm = _create_vm(db, tenant, provider_id="host:vm", disk_bytes=1000)
    measurements = [
        {"measurement": "host_ext4_superblock", "storage_used_bytes": 800, "storage_limit_bytes": 1000, "storage_percent": 80.0},
        {"measurement": "host_ext4_superblock", "storage_used_bytes": 950, "storage_limit_bytes": 1000, "storage_percent": 95.0},
        {"measurement": "host_ext4_superblock", "storage_used_bytes": 1000, "storage_limit_bytes": 1000, "storage_percent": 100.0},
    ]

    def storage_usage(provider_id):
        return measurements.pop(0)

    monkeypatch.setattr(api.provider, "storage_usage", storage_usage, raising=False)
    for _ in measurements[:]:
        response = client.get(f"/v1/vms/{vm.id}/usage", headers=_auth(raw))
        assert response.status_code == 200

    db.expire_all()
    kinds = [row.event_type for row in db.query(VMEvent).filter(VMEvent.vm_id == vm.id).all()]
    assert sorted(kinds) == [
        "vm.storage.full",
        "vm.storage.warning_80",
        "vm.storage.warning_95",
    ]
    monkeypatch.setattr(
        api.provider,
        "storage_usage",
        lambda provider_id: {
            "measurement": "host_ext4_superblock",
            "storage_used_bytes": 500,
            "storage_limit_bytes": 1000,
            "storage_percent": 90.0,
        },
        raising=False,
    )
    response = client.get(f"/v1/vms/{vm.id}/usage", headers=_auth(raw))
    assert response.status_code == 200
    assert response.json()["storage_measurement"].startswith("unavailable")


def test_host_heartbeat_validates_payload_and_auth(client, db):
    response = client.post(
        "/v1/host/heartbeat",
        json={"name": "host-1", "cpu_total": -1},
        headers=_host_auth("a" * 32),
    )
    assert response.status_code == 422
    response = client.post("/v1/host/heartbeat", json={"name": "host-1"})
    assert response.status_code == 401


def test_host_command_claim_token_is_one_time(client, db):
    secret = "host-secret-" + secrets.token_hex(16)
    secret_hash = hashlib.sha256((secret + settings.api_key_pepper).encode()).hexdigest()
    host = Host(
        name="queue-host",
        secret_hash=secret_hash,
        status="online",
        last_seen_at=datetime.now(timezone.utc),
    )
    db.add(host)
    db.flush()
    command = HostCommand(
        host_id=host.id,
        vm_id="11111111-1111-1111-1111-111111111111",
        action="inspect",
        status="pending",
        payload="{}",
    )
    db.add(command)
    db.commit()

    response = client.get(f"/v1/host/commands/next?host_id={host.id}", headers=_host_auth(secret))
    assert response.status_code == 200
    claimed = response.json()
    assert claimed["command_id"] == command.id
    assert len(claimed["claim_token"]) >= 32

    bad = client.post(
        f"/v1/host/commands/{command.id}/ack?host_id={host.id}",
        json={"claim_token": "x" * 40, "success": True, "result": {}},
        headers=_host_auth(secret),
    )
    assert bad.status_code == 403
    good = client.post(
        f"/v1/host/commands/{command.id}/ack?host_id={host.id}",
        json={"claim_token": claimed["claim_token"], "success": True, "result": {"status": "stopped"}},
        headers=_host_auth(secret),
    )
    assert good.status_code == 200
    replay = client.post(
        f"/v1/host/commands/{command.id}/ack?host_id={host.id}",
        json={"claim_token": claimed["claim_token"], "success": True, "result": {}},
        headers=_host_auth(secret),
    )
    assert replay.status_code == 404
    wrong_host = client.get(
        f"/v1/host/commands/next?host_id={host.id}", headers=_host_auth("b" * 40)
    )
    assert wrong_host.status_code == 403
