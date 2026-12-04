import struct
from nexora.providers.firecracker import FirecrackerProvider


def _ext4_superblock_file(path, used_percent, *, bigalloc=False):
    total_blocks = (32 * 1024**3) // 4096
    free_blocks = int(total_blocks * (100 - used_percent) / 100)
    superblock = bytearray(1024)
    struct.pack_into("<I", superblock, 4, total_blocks)
    struct.pack_into("<I", superblock, 12, free_blocks)
    struct.pack_into("<I", superblock, 24, 2)
    struct.pack_into("<H", superblock, 56, 0xEF53)
    struct.pack_into("<I", superblock, 100, 0x200 if bigalloc else 0)
    path.write_bytes(b"\0" * 1024 + superblock)


def test_host_measures_ext4_usage_from_guest_filesystem_superblock(tmp_path):
    image = tmp_path / "rootfs.ext4"
    _ext4_superblock_file(image, 80)
    usage = FirecrackerProvider._read_ext4_usage(image)
    assert usage["filesystem"] == "ext4"
    assert usage["storage_limit_bytes"] == 32 * 1024**3
    assert 79.9 <= usage["storage_percent"] <= 80.1
    assert usage["storage_used_bytes"] > 0
    assert usage["measurement"] == "host_ext4_superblock"


def test_host_storage_meter_rejects_non_ext4_and_bigalloc_images(tmp_path):
    import pytest
    image = tmp_path / "invalid.ext4"
    image.write_bytes(b"\0" * 2048)
    with pytest.raises(RuntimeError, match="ext4 superblock"):
        FirecrackerProvider._read_ext4_usage(image)
    _ext4_superblock_file(image, 80, bigalloc=True)
    with pytest.raises(RuntimeError, match="bigalloc"):
        FirecrackerProvider._read_ext4_usage(image)
