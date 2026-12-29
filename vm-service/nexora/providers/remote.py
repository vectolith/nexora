"""Durable control-plane adapter for authenticated KVM host command workers."""
from __future__ import annotations
import json
import time
import uuid
from datetime import timedelta
from sqlalchemy import select
from ..config import settings
from ..db import SessionLocal
from ..models import Host, HostCommand, VM
from ..runtime import utcnow


class RemoteHostProvider:
    def __init__(self, timeout_seconds: int = 150):
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _split(provider_id: str) -> tuple[str, str]:
        try:
            host_id, vm_id = provider_id.split(":", 1)
            return str(uuid.UUID(host_id)), str(uuid.UUID(vm_id))
        except (ValueError, AttributeError) as exc:
            raise RuntimeError("Invalid remote VM provider reference") from exc

    def _reserve_and_enqueue(self, vm_id: str, image: str, vcpus: int, memory_mib: int, disk_bytes: int) -> tuple[str, str]:
        db = SessionLocal()
        try:
            cutoff = utcnow() - timedelta(seconds=30)
            hosts = db.scalars(select(Host).where(Host.status == "online", Host.last_seen_at >= cutoff)
                               .order_by(Host.memory_available_mib.desc()).with_for_update()).all()
            selected = None
            for host in hosts:
                effective_free = min(host.memory_available_mib, host.memory_total_mib - host.memory_reserved_mib)
                disk_free = min(host.disk_available_bytes, host.disk_total_bytes - host.disk_reserved_bytes)
                if effective_free >= memory_mib + 1024 and host.cpu_total - host.vcpus_reserved >= vcpus and disk_free >= disk_bytes:
                    selected = host
                    break
            if selected is None:
                raise RuntimeError("No healthy KVM host has sufficient unreserved CPU, memory and persistent disk capacity")
            selected.memory_reserved_mib += memory_mib
            selected.vcpus_reserved += vcpus
            selected.disk_reserved_bytes += disk_bytes
            vm = db.get(VM, vm_id)
            if not vm: raise RuntimeError("Tenant VM reservation row is missing")
            command = HostCommand(host_id=selected.id, tenant_id=vm.tenant_id, vm_id=vm_id, action="provision", status="pending",
                                  payload=json.dumps({"image": image, "vcpus": vcpus, "memory_mib": memory_mib,
                                                      "disk_bytes": disk_bytes}, separators=(",", ":")))
            db.add(command)
            db.commit()
            return selected.id, command.id
        finally:
            db.close()

    def _dispatch(self, host_id: str, vm_id: str, action: str, payload: dict | None = None) -> dict:
        db = SessionLocal()
        try:
            tenant_id = db.scalar(select(VM.tenant_id).where(VM.id == vm_id))
            command = HostCommand(host_id=host_id, tenant_id=tenant_id, vm_id=vm_id, action=action,
                                  payload=json.dumps(payload or {}, separators=(",", ":")), status="pending")
            db.add(command)
            db.commit()
            command_id = command.id
        finally:
            db.close()
        return self._wait(command_id)

    def provision(self, vm_id, image, vcpus, memory_mib, disk_bytes):
        db = SessionLocal()
        try:
            existing = db.scalar(select(HostCommand).where(HostCommand.vm_id == vm_id, HostCommand.action == "provision")
                                 .order_by(HostCommand.created_at.desc()).limit(1))
            if existing and existing.status == "succeeded":
                host_id = existing.host_id
                result = json.loads(existing.result or "{}")
                result["_host_command_id"] = existing.id
                command_id = None
            elif existing and existing.status in ("pending", "claimed"):
                host_id, command_id, result = existing.host_id, existing.id, None
            elif existing:
                host_id = existing.host_id
                command_id = None
                result = None
            else:
                db.close()
                db = None
                host_id, command_id = self._reserve_and_enqueue(vm_id, image, int(vcpus), int(memory_mib), int(disk_bytes))
                result = None
        finally:
            if db is not None: db.close()
        if result is None and command_id:
            result = self._wait(command_id)
        elif result is None:
            result = self._dispatch(host_id, vm_id, "provision", {
                "image": image, "vcpus": int(vcpus), "memory_mib": int(memory_mib), "disk_bytes": int(disk_bytes)
            })
        provider_id = str(uuid.UUID(result.get("provider_id", vm_id)))
        return {"provider_id": f"{host_id}:{provider_id}",
                "verification_started_at_epoch": result.get("verification_started_at_epoch"),
                "verification_stopped_at_epoch": result.get("verification_stopped_at_epoch"),
                "vmm_started_verified": bool(result.get("vmm_started_verified", False)),
                "_host_command_id": result.get("_host_command_id")}

    def _wait(self, command_id: str) -> dict:
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            db = SessionLocal()
            try:
                row = db.get(HostCommand, command_id)
                if row is None: raise RuntimeError("Durable host command disappeared")
                if row.status == "succeeded":
                    result = json.loads(row.result or "{}")
                    result["_host_command_id"] = row.id
                    return result
                if row.status == "failed": raise RuntimeError(f"Host execution failed: {row.error or 'unspecified host error'}")
            finally: db.close()
            time.sleep(0.25)
        raise TimeoutError(f"Host command {command_id} remains durable and has not completed")

    def start(self, provider_id, runtime_seconds: int, runtime_day_utc: str):
        host_id, vm_id = self._split(provider_id)
        if runtime_seconds <= 0:
            raise RuntimeError("No daily runtime allowance remains")
        return self._dispatch(host_id, vm_id, "start", {"runtime_seconds": int(runtime_seconds), "runtime_day_utc": runtime_day_utc})

    def stop(self, provider_id):
        host_id, vm_id = self._split(provider_id)
        return self._dispatch(host_id, vm_id, "stop")

    def storage_usage(self, provider_id):
        host_id, vm_id = self._split(provider_id)
        return self._dispatch(host_id, vm_id, "storage_usage")

    def delete(self, provider_id, remove_volume=False):
        host_id, vm_id = self._split(provider_id)
        if remove_volume:
            raise RuntimeError("Secure volume deletion is unavailable until per-tenant encryption and key destruction are implemented")
        db = SessionLocal()
        try:
            existing = db.scalar(select(HostCommand).where(HostCommand.host_id == host_id, HostCommand.vm_id == vm_id,
                                                             HostCommand.action == "delete", HostCommand.status == "succeeded")
                                 .order_by(HostCommand.created_at.desc()).limit(1))
            if existing:
                return json.loads(existing.result or "{}")
        finally:
            db.close()
        return self._dispatch(host_id, vm_id, "delete", {"remove_volume": False})

    def inspect(self, provider_id):
        host_id, vm_id = self._split(provider_id)
        return self._dispatch(host_id, vm_id, "inspect")
