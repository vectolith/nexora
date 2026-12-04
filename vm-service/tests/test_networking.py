import ipaddress
import uuid
from unittest.mock import patch

import pytest

from nexora.networking import (
    POOL, configure_tenant_network, guest_kernel_ip_argument, tenant_subnet,
)


def test_tenant_subnet_is_stable_and_inside_reserved_pool():
    vm_id = str(uuid.uuid4())
    first = tenant_subnet(vm_id)
    assert first == tenant_subnet(vm_id)
    assert first.prefixlen == 30
    assert first.subnet_of(POOL)
    assert first.network_address + 1 < first.broadcast_address


def test_tenant_subnet_probes_when_collision_is_present():
    vm_id = str(uuid.uuid4())
    first = tenant_subnet(vm_id)
    second = tenant_subnet(vm_id, {str(first)})
    assert second != first
    assert second.subnet_of(POOL)


def test_guest_kernel_ip_argument_uses_static_point_to_point_addresses():
    arg = guest_kernel_ip_argument({"guest_ip": "100.64.0.2", "host_ip": "100.64.0.1"})
    assert arg == "ip=100.64.0.2::100.64.0.1:255.255.255.252::eth0:off"


def test_network_configuration_rejects_out_of_pool_network():
    with patch("nexora.networking.shutil.which", return_value="/usr/sbin/nft"):
        with pytest.raises(RuntimeError, match="reserved CGNAT pool"):
            configure_tenant_network(str(uuid.uuid4()), "aft123", "eth0", "192.0.2.0/30")


def test_network_configuration_emits_isolation_and_nat_rules():
    vm_id = str(uuid.uuid4())
    with patch("nexora.networking.shutil.which", return_value="/usr/sbin/nft"), \
         patch("nexora.networking.subprocess.run") as run:
        result = configure_tenant_network(vm_id, "aft123", "eth0", "100.64.0.0/30")
    nft_call = next(call for call in run.call_args_list if call.args[0][:2] == ["nft", "-f"])
    script = nft_call.kwargs["input"]
    assert result["host_ip"] == "100.64.0.1"
    assert result["guest_ip"] == "100.64.0.2"
    assert 'iifname "aft123" oifname "eth0" ip saddr 100.64.0.2 accept' in script
    assert 'oifname "aft123" drop' in script
    assert 'ip saddr 100.64.0.2 oifname "eth0" masquerade' in script
