# Nexora production acceptance record

**Status: BLOCKED — NOT ACCEPTED FOR PRODUCTION.** This record is generated from the current repository and must be updated only with reproducible evidence from the target KVM host.

## Acceptance gates

| Gate | Required evidence | Current status |
|---|---|---|
| Tenant registration and API-key auth | Automated API/security tests | 81 tests pass and 1 real-KVM integration test is skipped because KVM prerequisites are unavailable; broader security review outstanding |
| Tenant isolation | Cross-tenant access tests across every resource and admin boundary | Partial; VM read isolation and developer/admin RBAC tests pass |
| Real Ubuntu microVM | Real KVM integration test with guest boot verification | Blocked: no KVM host in build environment; current integration test verifies VMM state, not guest OS readiness |
| Firecracker/jailer isolation | Host audit of jailer, cgroup v2, namespaces, seccomp, host hardening | Blocked |
| Per-tenant networking | Namespace/bridge/firewall tests including cross-tenant packet denial | Implementation and unit tests present; live KVM guest-addressing, egress, cross-tenant packet-denial and host-firewall tests are blocked |
| Persistent 32 GiB storage | Real guest write, stop, host restart, start, read-back test | Blocked; provider creates and preallocates a fixed-size 32 GiB file-backed ext4 guest disk and reserves host capacity; real guest write/read-back, host-reboot verification, encryption and volume recovery remain missing |
| Storage telemetry/enforcement | Host-measured usage and 80/95/100% threshold tests | Host-side ext4 superblock measurement is refreshed by the durable scheduler for VMs on online hosts; durable 80/95/100% threshold events and retry-on-failure behavior are implemented and unit-tested. Guest-side fresh `statfs` telemetry and real KVM validation remain outstanding |
| Runtime allowance | Concurrent start, UTC midnight, host watchdog, process crash and host reboot tests | Watchdog and lease logic implemented; KVM crash/reboot acceptance blocked |
| Host command security | Authenticated durable command queue, replay protection, acknowledgements and recovery | Durable queue, one-time claim tokens, per-host secret hashes and production mTLS client enforcement implemented; certificate issuance/revocation/rotation drills remain outstanding |
| Python/TypeScript SDKs | Build and API contract tests | SDK source builds and focused Python/TypeScript request tests pass; full API contract coverage and webhook SDK support remain outstanding |
| Dashboard | Developer and admin permission tests | Partial; admin inventory, audit, tenant suspend/reactivate API controls and guard tests exist; broader operational workflows and dashboard controls remain incomplete |
| Backups and recovery | Restore drill with measured RPO/RTO | PostgreSQL custom-format backup/restore scripts, checksum validation and a daily systemd timer are implemented and unit-tested; VM-volume backups and a real PostgreSQL restore drill remain outstanding |
| Deployment | Successful deployment on target host with evidence | Not performed |

## Reproduction

Control-plane checks:

```bash
python -m compileall -q nexora packages/python-sdk/nexora_sdk
pytest -q
```

Real-host checks:

```bash
sudo scripts/check-production-host.sh
NEXORA_ENV=production PROVIDER=remote \
  NEXORA_RUN_FIRECRACKER_INTEGRATION=1 pytest -q tests/integration
```

When explicitly run on a suitable host, the integration test requires a valid `ubuntu-26.10` image manifest and a disposable KVM host. It provisions a real Firecracker VMM instance and leaves the volume for inspection. It does not yet prove guest OS readiness, networking, runtime deadline enforcement, encryption or storage telemetry.

## Evidence policy

- A skipped integration test is not a pass.
- A unit-test fake is not a VM.
- A Firecracker API `Running` state is not proof that Ubuntu completed boot.
- A preallocated 32 GiB backing file is not proof of guest filesystem persistence after a real host reboot or of encrypted deletion.
- Unit tests of the host watchdog are not proof of shutdown under real KVM host load or process failure.
- No deployment, backup, restore, or security result may be claimed without recorded commands, timestamps, host identity and raw output.

The machine-readable run record is `evidence/acceptance-run.json`. The current recorded run has 81 passing tests, 1 skipped KVM integration test, all seven local build/syntax checks passing, no `/dev/kvm` or `/dev/net/tun`, no Firecracker/jailer binaries, and no verified image manifest. The record is intentionally `BLOCKED`, not a release certificate.
