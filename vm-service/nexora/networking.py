"""Tenant-isolated IPv4 networking for Firecracker TAP devices.

Each VM receives a deterministic /30 from a dedicated CGNAT pool. A TAP is
routed directly (not bridged) and receives its own nftables rules: tenant
source-address validation, outbound-only forwarding, established return traffic,
and source NAT. No tenant-to-tenant forwarding is permitted.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import shutil
import subprocess
import uuid
from pathlib import Path

POOL = ipaddress.ip_network("100.64.0.0/10")
SUBNET_COUNT = POOL.num_addresses // 4
_IFACE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


def tenant_subnet(vm_id: str, occupied: set[str] | None = None) -> ipaddress.IPv4Network:
    """Allocate a stable /30, linearly probing to avoid existing assignments."""
    canonical = uuid.UUID(str(vm_id))
    occupied = occupied or set()
    index = int.from_bytes(hashlib.sha256(canonical.bytes).digest()[:4], "big") % SUBNET_COUNT
    for _ in range(SUBNET_COUNT):
        network = ipaddress.ip_network((int(POOL.network_address) + index * 4, 30))
        if str(network) not in occupied:
            return network
        index = (index + 1) % SUBNET_COUNT
    raise RuntimeError("NEXORA tenant IPv4 pool is exhausted")


def discover_uplink() -> str:
    """Resolve the default IPv4 egress interface without invoking a shell."""
    if not shutil.which("ip"):
        raise RuntimeError("iproute2 is required for tenant networking")
    result = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise RuntimeError("Cannot discover a default IPv4 egress route for tenant networking")
    fields = result.stdout.split()
    try:
        uplink = fields[fields.index("dev") + 1]
    except (ValueError, IndexError) as exc:
        raise RuntimeError("Default IPv4 route did not identify an egress interface") from exc
    if not _IFACE.fullmatch(uplink):
        raise RuntimeError("Discovered uplink interface name is invalid")
    return uplink


def configure_tenant_network(vm_id: str, tap: str, uplink: str, network: str) -> dict:
    """Configure a routed, outbound-only tenant link. Requires host root."""
    canonical = uuid.UUID(str(vm_id)).hex
    if not _IFACE.fullmatch(tap) or not _IFACE.fullmatch(uplink):
        raise RuntimeError("Invalid TAP or uplink interface name")
    subnet = ipaddress.ip_network(network, strict=True)
    if subnet.prefixlen != 30 or not subnet.subnet_of(POOL):
        raise RuntimeError("Tenant network must be a /30 inside the reserved CGNAT pool")
    host_ip = str(subnet.network_address + 1)
    guest_ip = str(subnet.network_address + 2)
    table = "nx_" + canonical
    if not shutil.which("nft"):
        raise RuntimeError("nftables is required for tenant-isolated forwarding")
    script = "\n".join([
        f"add table inet {table}",
        f"add chain inet {table} forward {{ type filter hook forward priority filter; policy accept; }}",
        f'add rule inet {table} forward iifname "{tap}" oifname "{uplink}" ip saddr {guest_ip} accept',
        f'add rule inet {table} forward iifname "{tap}" drop',
        f'add rule inet {table} forward oifname "{tap}" ip daddr {guest_ip} ct state established,related accept',
        f'add rule inet {table} forward oifname "{tap}" drop',
        f"add chain inet {table} postrouting {{ type nat hook postrouting priority srcnat; policy accept; }}",
        f'add rule inet {table} postrouting ip saddr {guest_ip} oifname "{uplink}" masquerade',
        "",
    ])
    subprocess.run(["ip", "addr", "replace", f"{host_ip}/30", "dev", tap], check=True, capture_output=True, timeout=5)
    subprocess.run(["ip", "link", "set", "dev", tap, "up"], check=True, capture_output=True, timeout=5)
    subprocess.run(["sysctl", "-w", "net.ipv4.ip_forward=1"], check=True, capture_output=True, timeout=5)
    existing = subprocess.run(["nft", "list", "table", "inet", table], capture_output=True, timeout=5)
    if existing.returncode != 0:
        try:
            subprocess.run(["nft", "-f", "-"], input=script, text=True, check=True, capture_output=True, timeout=10)
        except Exception:
            subprocess.run(["ip", "addr", "del", f"{host_ip}/30", "dev", tap], check=False, capture_output=True)
            raise
    return {"network": str(subnet), "host_ip": host_ip, "guest_ip": guest_ip,
            "prefix_length": 30, "uplink": uplink, "nft_table": table}


def remove_tenant_network(vm_id: str, tap: str, host_ip: str | None = None) -> None:
    canonical = uuid.UUID(str(vm_id)).hex
    table = "nx_" + canonical
    if shutil.which("nft"):
        subprocess.run(["nft", "delete", "table", "inet", table], check=False, capture_output=True, timeout=5)
    if host_ip and shutil.which("ip"):
        subprocess.run(["ip", "addr", "del", f"{host_ip}/30", "dev", tap], check=False, capture_output=True, timeout=5)
    if shutil.which("ip"):
        subprocess.run(["ip", "link", "delete", tap], check=False, capture_output=True, timeout=5)


def guest_kernel_ip_argument(network_config: dict, tap: str = "eth0") -> str:
    """Linux kernel ipconfig syntax for deterministic static guest addressing."""
    if not _IFACE.fullmatch(tap):
        raise RuntimeError("Invalid guest interface name")
    return (f"ip={network_config['guest_ip']}::{network_config['host_ip']}:"
            f"255.255.255.252::{tap}:off")
