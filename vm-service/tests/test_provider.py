import pytest
from nexora.providers import get_provider
from nexora.config import Settings


def test_development_provider_is_disabled_by_default():
    assert get_provider(Settings(environment="development", provider="disabled")) is None


def test_production_rejects_disabled_provider():
    with pytest.raises(RuntimeError, match="cannot start"):
        get_provider(Settings(environment="production", provider="disabled"))


def test_production_rejects_unrecognized_provider_name():
    with pytest.raises(RuntimeError, match="Unsupported provider"):
        get_provider(Settings(environment="production", provider="unknown-provider"))


def test_firecracker_is_not_available_in_development():
    with pytest.raises(RuntimeError, match="Unsupported provider"):
        get_provider(Settings(environment="development", provider="firecracker"))


def test_persistent_disk_is_inside_the_jailer_root(tmp_path):
    from nexora.providers.firecracker import FirecrackerProvider
    provider = FirecrackerProvider.__new__(FirecrackerProvider)
    provider.root = tmp_path / "state"
    provider.jailer_root = tmp_path / "jailer"
    paths = provider._paths("12345678-1234-5678-1234-567812345678")
    assert paths["disk"].name == "rootfs.ext4"
    assert paths["disk"].parent == paths["jailer"] / "root"
    assert paths["socket"].parent == paths["jailer"] / "root" / "run"


def test_remote_provider_reference_is_host_scoped():
    from nexora.providers.remote import RemoteHostProvider
    host_id = "12345678-1234-5678-1234-567812345678"
    vm_id = "87654321-4321-8765-4321-876543218765"
    assert RemoteHostProvider._split(host_id + ":" + vm_id) == (host_id, vm_id)
    with pytest.raises(RuntimeError, match="Invalid remote"):
        RemoteHostProvider._split("not-a-host-ref")


def test_production_selects_remote_host_provider_without_local_kvm():
    from nexora.providers.remote import RemoteHostProvider
    provider = get_provider(Settings(environment="production", provider="remote"))
    assert isinstance(provider, RemoteHostProvider)
