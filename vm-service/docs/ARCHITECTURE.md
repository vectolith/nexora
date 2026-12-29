# Architecture and verified implementation boundary

The architecture separates the tenant-facing control plane from privileged KVM hosts. The FastAPI control plane owns identity, tenant-scoped metadata, API keys, idempotency and the runtime ledger. It enqueues durable host commands. The host agent claims commands with one-time tokens, runs the local Firecracker executor and acknowledges results. The independent host watchdog enforces runtime leases without relying on API or scheduler availability. Firecracker is the microVM VMM and the upstream jailer is the process isolation boundary. PostgreSQL is the production source of truth.

## Host executor and scheduler implementation status

The tracked source now includes `nexora/providers/firecracker.py` and `nexora/scheduler.py`. The host executor requires a schema-versioned image manifest with verified kernel and rootfs SHA-256 digests. It creates a per-VM ext4 disk under the jailer chroot, configures a routed TAP and per-VM nftables policy, launches Firecracker through the upstream jailer, verifies VMM state through the API socket, retains the disk across stop/start, measures ext4 block counters from the host superblock, and enforces runtime leases using monotonic deadlines tied to the host boot ID. The watchdog invokes that enforcement independently of the control plane.

VM deletion is a host-command teardown: it stops the process, removes the TAP/nftables policy, unlinks the per-VM disk and releases the control-plane host reservation. The default delete does not claim secure erasure; requesting `remove_volume=true` is rejected until encrypted volume keys and key destruction exist. Both the scheduler sweep and the manual usage endpoint share the same measurement validation and 80/95/100% threshold calculations.

The scheduler polls only VMs assigned to hosts with fresh heartbeats, validates host-side ext4 measurements against the allocated disk size, persists usage, and records threshold-crossing events at 80%, 95%, and 100%. Failed measurements receive bounded in-process exponential backoff; a scheduler restart resets that optimization but does not alter persisted VM accounting.

Implementation presence is not acceptance. The Firecracker integration test is opt-in and must run on a disposable, suitably provisioned KVM host with verified images, jailer, cgroup v2 delegation, TAP, nftables and adequate disk. Guest userspace readiness, SSH access, live tenant network isolation, host reboot recovery, encrypted volumes and secure deletion remain incomplete. Keep production customer hosting disabled until the real-host acceptance gates pass.

## Major production blockers

- Host authentication uses a unique per-host bearer secret stored as a hash in PostgreSQL, a separate enrollment token for first registration, and mutual TLS client certificates at the reverse proxy. The host agent fails closed without its production client certificate and private key. Certificate issuance, revocation and rotation are operator-managed and require external acceptance testing. Running the API as root is not an acceptable workaround.
- The host-local runtime watchdog and monotonic lease accounting are implemented but have not been validated on real KVM under process crash, host reboot, or clock-failure conditions.
- PostgreSQL tenant-row locks and a unique active-session index serialize lifecycle accounting. The host lease carries the remaining first-day allowance and resets to the full daily allowance at UTC midnight. These guarantees still need real-host concurrency and crash testing.
- A 32 GiB guest block image is fully allocated on the host filesystem and host capacity is reserved transactionally. Each tenant TAP is routed on a deterministic, collision-checked /30 from 100.64.0.0/10, without a shared bridge. Per-VM nftables rules constrain source addresses, drop cross-tenant and unsolicited inbound forwarding, permit established return traffic, and NAT guest egress. This policy has unit tests but still requires live multi-tenant KVM and guest-network integration acceptance. The scheduler periodically samples ext4 superblock block counters on the host, applies 80/95/100% threshold events transactionally, and backs off after failed host measurements. This is host-measured filesystem metadata, not guest `statfs`; it has not been validated against a real running guest. Encrypted per-tenant volume keys and secure key destruction are not implemented.
- Guest SSH key injection, guest userspace readiness signaling, a tenant-facing SSH transport, and live network integration tests are not complete.
- Administrator endpoints provide tenant/host/command/audit inventory and tenant suspend/reactivate controls. Broader operational workflows, webhook delivery, unauthenticated registration/login throttling, comprehensive audit retention and production security tests remain incomplete.

## Runtime execution requirements; acceptance pending

Charge only intervals during which the host confirms the Firecracker guest is running. Split intervals at UTC midnight and charge each UTC date independently. Reserve remaining tenant-day budget transactionally before starting a guest. The control plane records runtime sessions and UTC-day accounting. Host-side monotonic deadline enforcement cannot operate until the missing Firecracker provider and watchdog executor exist. Restart/crash/reboot guarantees are not verified.

## Storage execution requirements; acceptance pending

The control plane records a 32 GiB disk allocation and capacity reservations, but the missing host provider means no guest disk is currently created, reused, or measured by this repository. Host-measured ext4 usage sampling and durable 80/95/100% warning events must be implemented and tested with a real guest. Secure deletion requires encrypted per-tenant volume keys and verified key destruction; overwrite is not accepted as secure erasure on SSD or copy-on-write storage.
