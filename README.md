# NEXORA

**NEXORA is a multi-tenant Virtual Machine-as-a-Service (VMaaS) platform built around Firecracker microVMs.**

The repository contains the product source under [vm-service/](vm-service/), alongside the NEXORA brand identity and design assets.

## Product

NEXORA separates the tenant-facing control plane from privileged Linux KVM hosts.

- FastAPI control plane for tenant identity, API keys, VM lifecycle, usage, events and administration.
- Durable host-command queue with per-host authentication and one-time command claims.
- Host agent for Firecracker execution on dedicated KVM machines.
- Independent host watchdog for runtime lease enforcement.
- Per-VM routed networking and nftables isolation.
- PostgreSQL persistence, migrations, backups and operational monitoring.
- Python and TypeScript SDKs.

See [the VMaaS source README](vm-service/README.md) for development and deployment instructions.

## Repository layout

- `vm-service/` — product implementation, tests, SDKs, deployment, migrations and operations.
- `01-LOGO/`, `03-COLOUR-SYSTEM/`, `04-TYPOGRAPHY/`, `05-BRAND-GUIDELINES/`, `06-PRODUCT-DESIGN/`, `07-WEBSITE-DESIGN/`, `08-BRAND-APPLICATIONS/`, `09-DESIGN-TOKENS/`, `10-SOURCE-FILES/` — NEXORA identity and design system.

## Release status

**Not production accepted.** The codebase includes the control plane and host-side implementation, but production acceptance requires a suitably provisioned Linux KVM host and reproducible evidence for guest boot, jailer isolation, live tenant networking, storage persistence, runtime enforcement under host failure, and recovery. Read [vm-service/docs/ACCEPTANCE.md](vm-service/docs/ACCEPTANCE.md) before treating this as a customer-hosting release.

## License

See [LICENSE](LICENSE).
