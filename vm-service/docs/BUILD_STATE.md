# NEXORA build state

**Release status: BLOCKED — NOT PRODUCTION ACCEPTED.**

This is the renamed NEXORA engineering candidate. It is not a customer-hosting release. The application has no mock VM provider selectable at runtime. In development, VM provisioning is disabled and fails closed; test doubles remain confined to automated tests.

## Verified in the current execution environment

- Python compilation passed.
- Python/API/security/runtime/migration/networking/admin suite: 81 passed, 1 real-KVM integration test skipped.
- Python SDK wheel build passed.
- TypeScript SDK build and tests: 3 passed.
- Host preflight and deployment shell syntax passed.
- Dashboard JavaScript syntax passed.
- Tenant networking implementation now creates deterministic per-tenant /30 routed TAP links and per-VM nftables egress/isolation policies; unit tests cover address allocation and policy generation.
- Production host-agent mTLS client enforcement and reverse-proxy verification policy are implemented; certificate issuance, revocation and rotation remain operator-managed.
- Administrator API and dashboard support tenant suspend/reactivate with guards against self-suspension and suspension while VMs are running or provisioning.
- The acceptance runner completed and recorded a BLOCKED result. All seven local build/syntax checks passed.
- No real KVM integration test or production deployment was run.

## Confirmed infrastructure limitations

The current environment has no `/dev/kvm`, no `/dev/net/tun`, no Firecracker binary, no jailer binary, no nftables binary, no `resize2fs`, insufficient free disk for a 32 GiB guest plus reserve, and no verified Ubuntu image manifest. It therefore cannot demonstrate guest boot, hypervisor isolation, live tenant networking, actual runtime expiry, persistent guest writes, or host reboot recovery.

## Remaining production gates

1. Real Ubuntu guest userspace boot/readiness and tenant SSH access.
2. Live multi-tenant network isolation, guest address assignment, egress and host firewall acceptance on a KVM host.
3. Per-tenant encrypted volume lifecycle, cryptographic key destruction and secure deletion.
4. Guest write/stop/host-reboot/start/read-back persistence test.
5. Guest `statfs` parity and real KVM storage threshold validation.
6. Real-host runtime deadline, process-crash and reboot acceptance.
7. VM-volume backup/restore and measured recovery drill.
8. Remaining administrator operations, webhook workflows, certificate lifecycle drills and independent penetration testing.
9. Deployment and operational acceptance on a suitably provisioned Linux KVM host.

The authoritative machine-readable evidence is `evidence/acceptance-run.json`. The acceptance gate intentionally exits non-zero while production blockers remain. Do not describe this archive as production-ready or customer-hosting capable.
