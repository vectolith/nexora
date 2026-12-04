import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, BigInteger, Boolean, DateTime, ForeignKey, Text, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base
def now(): return datetime.now(timezone.utc)
class Tenant(Base):
    __tablename__="tenants"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    name: Mapped[str]=mapped_column(String(120), nullable=False)
    email: Mapped[str]=mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str]=mapped_column(String(255), nullable=False)
    role: Mapped[str]=mapped_column(String(20), default="developer", nullable=False)
    active: Mapped[bool]=mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)
class APIKey(Base):
    __tablename__="api_keys"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    tenant_id: Mapped[str]=mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    label: Mapped[str]=mapped_column(String(80), default="default")
    key_hash: Mapped[str]=mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str]=mapped_column(String(16))
    revoked: Mapped[bool]=mapped_column(Boolean, default=False)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)
class VM(Base):
    __tablename__="vms"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    tenant_id: Mapped[str]=mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    host_id: Mapped[str|None]=mapped_column(String(36), nullable=True, index=True)
    provider_id: Mapped[str|None]=mapped_column(String(255), nullable=True)
    name: Mapped[str]=mapped_column(String(120), default="nexora-vm")
    image: Mapped[str]=mapped_column(String(120), default="ubuntu-26.10")
    state: Mapped[str]=mapped_column(String(24), default="provisioning", index=True)
    vcpus: Mapped[int]=mapped_column(Integer, default=2)
    memory_mib: Mapped[int]=mapped_column(Integer, default=2048)
    disk_bytes: Mapped[int]=mapped_column(BigInteger, default=32*1024**3)
    storage_warning_level: Mapped[int]=mapped_column(Integer, nullable=False, default=0)
    disk_used_bytes: Mapped[int]=mapped_column(BigInteger, default=0)
    disk_usage_measured_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
class RuntimeSession(Base):
    __tablename__="runtime_sessions"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    vm_id: Mapped[str]=mapped_column(ForeignKey("vms.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str]=mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    day_utc: Mapped[str]=mapped_column(String(10), index=True)
    started_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    accounted_seconds: Mapped[int]=mapped_column(Integer, default=0)
    __table_args__=(
        Index("ix_runtime_tenant_day", "tenant_id", "day_utc"),
        Index("uq_runtime_active_vm", "vm_id", unique=True, sqlite_where=ended_at.is_(None), postgresql_where=ended_at.is_(None)),
    )
class VMEvent(Base):
    __tablename__="vm_events"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    tenant_id: Mapped[str]=mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    vm_id: Mapped[str]=mapped_column(String(36), index=True)
    event_type: Mapped[str]=mapped_column(String(60))
    detail: Mapped[str]=mapped_column(Text, default="{}")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)
class IdempotencyRecord(Base):
    __tablename__="idempotency_records"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    tenant_id: Mapped[str]=mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    key: Mapped[str]=mapped_column(String(128))
    request_hash: Mapped[str]=mapped_column(String(64))
    resource_id: Mapped[str]=mapped_column(String(36))
    __table_args__=(UniqueConstraint("tenant_id","key",name="uq_idempotency_tenant_key"),)
class Host(Base):
    __tablename__="hosts"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    name: Mapped[str]=mapped_column(String(120), unique=True)
    secret_hash: Mapped[str|None]=mapped_column(String(64), nullable=True)
    status: Mapped[str]=mapped_column(String(24), default="unknown")
    cpu_total: Mapped[int]=mapped_column(Integer, default=0)
    memory_total_mib: Mapped[int]=mapped_column(Integer, default=0)
    memory_available_mib: Mapped[int]=mapped_column(Integer, default=0)
    memory_reserved_mib: Mapped[int]=mapped_column(Integer, default=0)
    vcpus_reserved: Mapped[int]=mapped_column(Integer, default=0)
    disk_total_bytes: Mapped[int]=mapped_column(BigInteger, default=0)
    disk_available_bytes: Mapped[int]=mapped_column(BigInteger, default=0)
    disk_reserved_bytes: Mapped[int]=mapped_column(BigInteger, default=0)
    last_seen_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
class AuditLog(Base):
    __tablename__="audit_logs"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    actor_tenant_id: Mapped[str|None]=mapped_column(String(36), nullable=True, index=True)
    action: Mapped[str]=mapped_column(String(80))
    resource_id: Mapped[str|None]=mapped_column(String(36), nullable=True)
    detail: Mapped[str]=mapped_column(Text, default="{}")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)


class HostCommand(Base):
    __tablename__="host_commands"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    host_id: Mapped[str]=mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str|None]=mapped_column(String(36), nullable=True, index=True)
    vm_id: Mapped[str]=mapped_column(String(36), index=True)
    action: Mapped[str]=mapped_column(String(24), nullable=False)
    payload: Mapped[str]=mapped_column(Text, default="{}")
    status: Mapped[str]=mapped_column(String(20), default="pending", index=True)
    claim_token_hash: Mapped[str|None]=mapped_column(String(64), nullable=True)
    attempts: Mapped[int]=mapped_column(Integer, default=0)
    result: Mapped[str|None]=mapped_column(Text, nullable=True)
    error: Mapped[str|None]=mapped_column(Text, nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=now)
    claimed_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__=(Index("ix_host_command_queue", "host_id", "status", "created_at"), Index("ix_host_command_reconcile", "applied_at", "status", "created_at"),)


class RateLimitBucket(Base):
    __tablename__="rate_limit_buckets"
    bucket_key: Mapped[str]=mapped_column(String(255), primary_key=True)
    window_start: Mapped[int]=mapped_column(BigInteger, nullable=False)
    count: Mapped[int]=mapped_column(Integer, nullable=False, default=0)
