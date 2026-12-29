# NEXORA VMaaS

NEXORA is a multi-tenant Virtual Machine-as-a-Service platform built around a FastAPI control plane and Firecracker microVM hosts.

## Components

- nexora/api.py: tenant API, API-key authentication, idempotent VM provisioning, lifecycle, usage, events and administrative endpoints.
- nexora/host_agent.py: authenticated host worker that claims durable commands and executes allow-listed operations.
- nexora/host_watchdog.py: independent host-local runtime enforcement.
- nexora/providers/: VM provider interfaces and remote host adapter.
- nexora/runtime.py: UTC-day runtime accounting.
- nexora/networking.py: per-VM routed /30 networking and nftables isolation.
- packages/: Python and TypeScript client SDKs.
- migrations/, deployment/, monitoring/, scripts/, tests/: schema, service units, observability, operations and validation.

## Implementation and acceptance status

The host-side Firecracker executor and storage scheduler are now present in tracked source. The host agent verifies kernel/rootfs SHA-256 values from a versioned image manifest, prepares a per-VM ext4 disk, configures a routed TAP/nftables policy, launches Firecracker through the jailer, confirms VMM state, preserves the disk across stop/start, measures ext4 usage from the host superblock, and enforces runtime deadlines with the independent watchdog. The scheduler polls hosts with fresh heartbeats and persists storage measurements and 80/95/100% threshold events with bounded retry backoff.

These are implemented code paths, not production acceptance evidence. The real-KVM integration test is opt-in and has not been run on a suitably provisioned host in this execution. Guest userspace readiness, SSH access, live network isolation, crash/reboot behavior, encrypted volumes and secure deletion remain acceptance blockers. Keep production customer hosting disabled until the real-host acceptance gates in docs/ACCEPTANCE.md pass.

## Development

    cp .env.example .env
    python -m venv .venv
    . .venv/bin/activate
    pip install -e ".[test]"
    NEXORA_ENV=development PROVIDER=disabled uvicorn nexora.api:app --reload
    pytest -q

Development mode deliberately disables VM execution. Production requires PostgreSQL, an enrolled remote KVM host, Firecracker and jailer on that host, cgroup v2, KVM/TUN devices, nftables, a verified image manifest and production TLS credentials.

## VM deletion semantics

`DELETE /v1/vms/{id}` tears down the VM on its assigned host: it stops the Firecracker process, removes the TAP and nftables policy, unlinks the per-VM root disk and releases the host capacity reservation. It returns `{"deleted": true, "volume_removed": true, "secure_erasure": false}`. Unlinking is ordinary deletion, not cryptographic erasure. `remove_volume=true` is refused with HTTP 409 because secure erasure requires encrypted per-tenant volume keys and verified key destruction, which are not implemented. Failed provisioning without a host allocation can be deleted; a VM still provisioning must wait until it completes or fails.

## Deployment and acceptance

Use docker-compose.yml for the control plane and PostgreSQL. Install the host-agent and watchdog systemd units on a dedicated hardened Linux KVM host. Read docs/ARCHITECTURE.md, docs/DEPLOYMENT.md, docs/OPERATIONS.md and docs/ACCEPTANCE.md before deployment.

**Release state: blocked pending real-host acceptance.** A passing unit suite is not evidence of guest boot, hypervisor isolation, tenant network isolation, persistent guest writes, runtime enforcement under host failure, or secure volume deletion.
