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

## Current implementation blocker

The repository currently references `nexora.providers.firecracker.FirecrackerProvider` from the provider package, host agent, watchdog and tests, but `nexora/providers/firecracker.py` is not present in the tracked source. The control-plane API and remote command transport are not a working VM execution path without that host executor. Do not deploy or advertise Firecracker provisioning as operational until the real provider is implemented and verified on a disposable KVM host.

## Development

    cp .env.example .env
    python -m venv .venv
    . .venv/bin/activate
    pip install -e ".[test]"
    NEXORA_ENV=development PROVIDER=disabled uvicorn nexora.api:app --reload
    pytest -q

Development mode deliberately disables VM execution. Production requires PostgreSQL, an enrolled remote KVM host, Firecracker and jailer on that host, cgroup v2, KVM/TUN devices, nftables, a verified image manifest and production TLS credentials.

## Deployment and acceptance

Use docker-compose.yml for the control plane and PostgreSQL. Install the host-agent and watchdog systemd units on a dedicated hardened Linux KVM host. Read docs/ARCHITECTURE.md, docs/DEPLOYMENT.md, docs/OPERATIONS.md and docs/ACCEPTANCE.md before deployment.

**Release state: blocked pending real-host acceptance.** A passing unit suite is not evidence of guest boot, hypervisor isolation, tenant network isolation, persistent guest writes, runtime enforcement under host failure, or secure volume deletion.
