"""Host-local Firecracker executor.

The host agent is the only process that imports this module. It runs as root on
a dedicated KVM host; the tenant-facing API never imports or instantiates it.

Image manifest schema (JSON):
{
  "schema_version": 1,
  "images": {
    "ubuntu-26.10": {
      "kernel": "/absolute/path/vmlinux",
      "kernel_sha256": "<sha256>",
      "rootfs": "/absolute/path/rootfs.ext4",
      "rootfs_sha256": "<sha256>"
    }
  }
}
Both image files are verified before a per-VM disk is created. No download,
fallback image, synthetic disk, or unverified binary is used.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from ..config import settings
from ..networking import (
    configure_tenant_network,
    discover_uplink,
    guest_kernel_ip_argument,
    remove_tenant_network,
    tenant_subnet,
)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: Path, timeout: float = 5):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(str(self.socket_path))
        self.sock = sock


class FirecrackerProvider:
    def __init__(self):
        self.root = Path(settings.vm_root)
        self.jailer_root = Path(settings.jailer_root)
        self.firecracker_bin = Path(settings.firecracker_bin)
        self.jailer_bin = Path(settings.jailer_bin)
        self.uid = settings.firecracker_uid
        self.gid = settings.firecracker_gid
        self.parent_cgroup = settings.jailer_parent_cgroup
        self.image_manifest = Path(settings.image_manifest)

    @staticmethod
    def _canonical_id(vm_id: str) -> str:
        try:
            parsed = uuid.UUID(str(vm_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise RuntimeError("VM identifier must be a UUID") from exc
        if str(parsed) != str(vm_id).lower():
            raise RuntimeError("VM identifier must use canonical UUID form")
        return str(parsed)

    def _paths(self, vm_id: str) -> dict[str, Path]:
        canonical = self._canonical_id(vm_id)
        jailer = self.jailer_root / "firecracker" / canonical.replace("-", "")
        chroot = jailer / "root"
        state = self.root / canonical
        return {
            "root": state,
            "jailer": jailer,
            "chroot": chroot,
            "disk": chroot / "rootfs.ext4",
            "kernel": chroot / "vmlinux",
            "socket": chroot / "run" / "firecracker.socket",
            "meta": state / "meta.json",
            "log": state / "firecracker.log",
            "pid": state / "jailer.pid",
        }

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _load_image(self, image_name: str) -> dict[str, Any]:
        try:
            manifest = json.loads(self.image_manifest.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot read verified image manifest: {self.image_manifest}") from exc
        if manifest.get("schema_version") != 1 or not isinstance(manifest.get("images"), dict):
            raise RuntimeError("Image manifest must use schema_version 1 and an images object")
        entry = manifest["images"].get(image_name)
        if not isinstance(entry, dict):
            raise RuntimeError(f"Image is not present in the verified manifest: {image_name}")
        result = {}
        for field in ("kernel", "rootfs"):
            raw_path = entry.get(field)
            expected = entry.get(field + "_sha256")
            if not isinstance(raw_path, str) or not raw_path:
                raise RuntimeError(f"Image manifest is missing {field}")
            if not isinstance(expected, str) or len(expected) != 64:
                raise RuntimeError(f"Image manifest is missing a valid {field}_sha256")
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = self.image_manifest.parent / candidate
            if candidate.is_symlink():
                raise RuntimeError(f"Image path must not be a symbolic link: {candidate}")
            try:
                path = candidate.resolve(strict=True)
            except OSError as exc:
                raise RuntimeError(f"Verified image file is missing: {candidate}") from exc
            if not path.is_file() or path.is_symlink():
                raise RuntimeError(f"Image path is not a regular file: {path}")
            actual = self._sha256(path)
            if not hmac.compare_digest(actual, expected.lower()):
                raise RuntimeError(f"Image SHA-256 mismatch for {field}: {path}")
            result[field] = str(path)
            result[field + "_sha256"] = actual
        self._read_ext4_usage(Path(result["rootfs"]))
        return result

    @staticmethod
    def _read_ext4_usage(path: Path) -> dict[str, Any]:
        """Read ext4 block accounting directly from the host-visible superblock."""
        try:
            with path.open("rb") as stream:
                stream.seek(1024)
                superblock = stream.read(1024)
        except OSError as exc:
            raise RuntimeError(f"Cannot read ext4 superblock from {path}") from exc
        if len(superblock) < 1024:
            raise RuntimeError("Invalid ext4 superblock: truncated filesystem metadata")
        magic = struct.unpack_from("<H", superblock, 56)[0]
        if magic != 0xEF53:
            raise RuntimeError("Invalid ext4 superblock: filesystem magic is missing")
        log_block_size = struct.unpack_from("<I", superblock, 24)[0]
        if log_block_size > 6:
            raise RuntimeError("Invalid ext4 superblock: unsupported block size")
        block_size = 1024 << log_block_size
        feature_ro_compat = struct.unpack_from("<I", superblock, 100)[0]
        if feature_ro_compat & 0x0200:
            raise RuntimeError("ext4 bigalloc filesystems are not supported by the storage meter")
        feature_incompat = struct.unpack_from("<I", superblock, 96)[0]
        total_blocks = struct.unpack_from("<I", superblock, 4)[0]
        free_blocks = struct.unpack_from("<I", superblock, 12)[0]
        if feature_incompat & 0x0080:
            total_blocks |= struct.unpack_from("<I", superblock, 336)[0] << 32
            free_blocks |= struct.unpack_from("<I", superblock, 344)[0] << 32
        if total_blocks <= 0 or free_blocks > total_blocks:
            raise RuntimeError("Invalid ext4 superblock: block counters are inconsistent")
        limit = total_blocks * block_size
        used = (total_blocks - free_blocks) * block_size
        if limit <= 0:
            raise RuntimeError("Invalid ext4 superblock: filesystem size is zero")
        return {
            "filesystem": "ext4",
            "storage_limit_bytes": limit,
            "storage_used_bytes": used,
            "storage_percent": (used / limit) * 100.0,
            "measurement": "host_ext4_superblock",
        }

    def _read_meta(self, vm_id: str) -> tuple[dict[str, Any], dict[str, Path]]:
        paths = self._paths(vm_id)
        try:
            meta = json.loads(paths["meta"].read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"VM metadata is unavailable or corrupt: {vm_id}") from exc
        if meta.get("vm_id") != self._canonical_id(vm_id):
            raise RuntimeError("VM metadata identity does not match its storage path")
        return meta, paths

    @staticmethod
    def _write_meta(paths: dict[str, Path], meta: dict[str, Any]) -> None:
        paths["root"].mkdir(parents=True, exist_ok=True)
        temporary = paths["meta"].with_suffix(".json.tmp")
        temporary.write_text(json.dumps(meta, sort_keys=True, separators=(",", ":")) + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, paths["meta"])

    @staticmethod
    def _boot_id() -> str:
        try:
            return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        except OSError:
            return "unknown"

    @staticmethod
    def _process_alive(pid: int | None, vm_id: str | None = None) -> bool:
        if not pid or pid <= 1:
            return False
        try:
            os.kill(pid, 0)
            if vm_id is not None:
                # A stale PID must never authorize signalling an unrelated host
                # process after a host-agent restart or PID reuse.
                command_line = Path(f"/proc/{pid}/cmdline").read_bytes()
                expected_id = uuid.UUID(vm_id).hex.encode()
                if b"--id\x00" + expected_id not in command_line:
                    return False
                if os.getpgid(pid) != pid:
                    return False
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except (OSError, ValueError):
            return False

    def _prepare_disk(self, source: Path, destination: Path, capacity: int) -> None:
        source_size = source.stat().st_size
        if source_size > capacity:
            raise RuntimeError("Verified root filesystem is larger than the requested VM disk")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        with destination.open("r+b") as stream:
            stream.truncate(capacity)
            if hasattr(os, "posix_fallocate"):
                os.posix_fallocate(stream.fileno(), 0, capacity)
        filesystem_size = self._read_ext4_usage(destination)["storage_limit_bytes"]
        if filesystem_size > capacity:
            raise RuntimeError("Root filesystem metadata exceeds the requested VM disk capacity")
        if filesystem_size < capacity:
            resize = shutil.which("resize2fs")
            if not resize:
                raise RuntimeError("resize2fs is required to expand the verified ext4 guest image")
            subprocess.run([resize, str(destination)], check=True, capture_output=True, timeout=300)
        os.chown(destination, self.uid, self.gid)
        os.chmod(destination, 0o600)

    def _occupied_networks(self) -> set[str]:
        occupied: set[str] = set()
        if not self.root.exists():
            return occupied
        for metadata_path in self.root.glob("*/meta.json"):
            try:
                value = json.loads(metadata_path.read_text()).get("network", {}).get("network")
                if isinstance(value, str):
                    occupied.add(value)
            except (OSError, json.JSONDecodeError, AttributeError):
                continue
        return occupied

    @staticmethod
    def _tap_name(vm_id: str) -> str:
        suffix = hashlib.sha256(uuid.UUID(vm_id).bytes).hexdigest()[:12]
        return "nx" + suffix

    def _create_tap(self, tap: str) -> None:
        if not shutil.which("ip"):
            raise RuntimeError("iproute2 is required to create the Firecracker TAP device")
        existing = subprocess.run(["ip", "link", "show", "dev", tap], capture_output=True, timeout=5)
        if existing.returncode == 0:
            raise RuntimeError(f"Refusing to reuse an unmanaged TAP device: {tap}")
        subprocess.run(
            ["ip", "tuntap", "add", "dev", tap, "mode", "tap", "user", str(self.uid)],
            check=True,
            capture_output=True,
            timeout=5,
        )

    def _ensure_network(self, meta: dict[str, Any]) -> dict[str, Any]:
        if meta.get("network_attached"):
            return meta["network"]
        tap = meta["tap"]
        self._create_tap(tap)
        try:
            uplink = settings.host_uplink_interface or discover_uplink()
            network = configure_tenant_network(meta["vm_id"], tap, uplink, meta["network"]["network"])
        except Exception:
            subprocess.run(["ip", "link", "delete", tap], check=False, capture_output=True)
            raise
        meta["network"] = network
        meta["network_attached"] = True
        return network

    def _api(self, socket_path: Path, method: str, endpoint: str, payload: dict | None = None) -> dict:
        connection = _UnixHTTPConnection(socket_path, timeout=5)
        body = None if payload is None else json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            connection.request(method, endpoint, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            if response.status < 200 or response.status >= 300:
                raise RuntimeError(
                    f"Firecracker API {method} {endpoint} returned HTTP {response.status}: "
                    f"{data.decode(errors='replace')[:1000]}"
                )
            if not data:
                return {}
            return json.loads(data)
        finally:
            connection.close()

    def _launch(self, meta: dict[str, Any], paths: dict[str, Path]) -> None:
        if not Path("/dev/kvm").exists() or not os.access("/dev/kvm", os.R_OK | os.W_OK):
            raise RuntimeError("A readable and writable /dev/kvm device is required")
        if not self.firecracker_bin.is_file() or not os.access(self.firecracker_bin, os.X_OK):
            raise RuntimeError(f"Firecracker executable is unavailable: {self.firecracker_bin}")
        if not self.jailer_bin.is_file() or not os.access(self.jailer_bin, os.X_OK):
            raise RuntimeError(f"Firecracker jailer executable is unavailable: {self.jailer_bin}")

        paths["chroot"].mkdir(parents=True, exist_ok=True)
        (paths["chroot"] / "run").mkdir(parents=True, exist_ok=True)
        kernel_source = Path(meta["kernel_source"])
        if not paths["kernel"].exists():
            shutil.copyfile(kernel_source, paths["kernel"])
            os.chown(paths["kernel"], self.uid, self.gid)
            os.chmod(paths["kernel"], 0o444)
        network = self._ensure_network(meta)
        mac_bytes = uuid.UUID(meta["vm_id"]).bytes[-4:]
        guest_mac = "02:fc:" + ":".join(f"{part:02x}" for part in mac_bytes)
        command = [
            str(self.jailer_bin),
            "--id", meta["vm_id"].replace("-", ""),
            "--exec-file", str(self.firecracker_bin),
            "--uid", str(self.uid),
            "--gid", str(self.gid),
            "--chroot-base-dir", str(self.jailer_root),
            "--cgroup-version", "2",
            "--parent-cgroup", self.parent_cgroup,
            "--api-sock", "/run/firecracker.socket",
        ]
        paths["jailer"].mkdir(parents=True, exist_ok=True)
        log = paths["log"].open("ab", buffering=0)
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            log.close()
        meta["pid"] = process.pid
        self._write_meta(paths, meta)

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Firecracker jailer exited during startup; inspect {paths['log']}")
            if paths["socket"].exists():
                try:
                    self._api(paths["socket"], "GET", "/")
                    break
                except (OSError, RuntimeError, http.client.HTTPException):
                    pass
            time.sleep(0.1)
        else:
            raise TimeoutError("Firecracker API socket did not become ready")

        boot_args = "console=ttyS0 reboot=k panic=1 pci=off root=/dev/vda rw " + guest_kernel_ip_argument(network)
        self._api(paths["socket"], "PUT", "/machine-config", {
            "vcpu_count": int(meta["vcpus"]),
            "mem_size_mib": int(meta["memory_mib"]),
            "smt": False,
            "track_dirty_pages": False,
        })
        self._api(paths["socket"], "PUT", "/boot-source", {
            "kernel_image_path": "/vmlinux",
            "boot_args": boot_args,
        })
        self._api(paths["socket"], "PUT", "/drives/rootfs", {
            "drive_id": "rootfs",
            "path_on_host": "/rootfs.ext4",
            "is_root_device": True,
            "is_read_only": False,
        })
        self._api(paths["socket"], "PUT", "/network-interfaces/eth0", {
            "iface_id": "eth0",
            "guest_mac": guest_mac,
            "host_dev_name": meta["tap"],
        })
        self._api(paths["socket"], "PUT", "/actions", {"action_type": "InstanceStart"})
        state = self._api(paths["socket"], "GET", "/vm")
        if str(state.get("state", "")).lower() != "running":
            raise RuntimeError(f"Firecracker did not confirm a running VM: {state}")
        meta["status"] = "running"

    def provision(self, vm_id: str, image: str, vcpus: int, memory_mib: int, disk_bytes: int) -> str:
        canonical = self._canonical_id(vm_id)
        paths = self._paths(canonical)
        if paths["meta"].exists():
            existing, _ = self._read_meta(canonical)
            expected = (image, int(vcpus), int(memory_mib), int(disk_bytes))
            actual = (existing["image"], existing["vcpus"], existing["memory_mib"], existing["disk_bytes"])
            if actual != expected:
                raise RuntimeError("VM already exists with a different immutable resource or image specification")
            return canonical

        if vcpus < 1 or memory_mib < 512 or disk_bytes < 1024**3:
            raise RuntimeError("VM resources are below the supported Firecracker minimum")
        verified = self._load_image(image)
        subnet = tenant_subnet(canonical, self._occupied_networks())
        paths["root"].mkdir(parents=True, exist_ok=True)
        paths["jailer"].mkdir(parents=True, exist_ok=True)
        paths["chroot"].mkdir(parents=True, exist_ok=True)
        self._prepare_disk(Path(verified["rootfs"]), paths["disk"], int(disk_bytes))
        shutil.copyfile(verified["kernel"], paths["kernel"])
        os.chown(paths["kernel"], self.uid, self.gid)
        os.chmod(paths["kernel"], 0o444)
        tap = self._tap_name(canonical)
        meta = {
            "schema_version": 1,
            "vm_id": canonical,
            "image": image,
            "kernel_source": verified["kernel"],
            "rootfs_source": verified["rootfs"],
            "kernel_sha256": verified["kernel_sha256"],
            "rootfs_sha256": verified["rootfs_sha256"],
            "vcpus": int(vcpus),
            "memory_mib": int(memory_mib),
            "disk_bytes": int(disk_bytes),
            "tap": tap,
            "network": {"network": str(subnet)},
            "network_attached": False,
            "status": "stopped",
            "pid": None,
            "started_at_epoch": None,
            "stopped_at_epoch": None,
            "runtime_deadline_epoch": None,
            "runtime_deadline_monotonic": None,
            "runtime_boot_id": None,
            "active_start_command_id": None,
            "start_commands": {},
        }
        self._write_meta(paths, meta)
        return canonical

    def start(self, provider_id: str, runtime_seconds: int, runtime_day_utc: str, command_id: str) -> dict:
        canonical = self._canonical_id(provider_id)
        meta, paths = self._read_meta(canonical)
        if int(runtime_seconds) <= 0:
            raise RuntimeError("No daily runtime allowance remains")
        if not isinstance(command_id, str) or not command_id:
            raise RuntimeError("A durable host command ID is required for start idempotency")
        previous = meta.get("start_commands", {}).get(command_id)
        if previous:
            if meta.get("active_start_command_id") == command_id and meta.get("status") == "running":
                if self._process_alive(meta.get("pid"), meta.get("vm_id")):
                    return {"status": "running", "started_at_epoch": meta["started_at_epoch"]}
                self._stop_process(meta, paths)
                return dict(meta["start_commands"][command_id])
            return dict(previous)

        if meta.get("status") == "running" and self._process_alive(meta.get("pid"), meta.get("vm_id")):
            return {"status": "running", "started_at_epoch": meta.get("started_at_epoch")}
        if meta.get("status") == "running":
            # A host-agent restart can leave stale metadata after the VMM died.
            # Tear down stale TAP/nftables state before rebuilding the VM.
            self._stop_process(meta, paths)

        from datetime import date, datetime, time as datetime_time, timedelta, timezone
        try:
            day = date.fromisoformat(runtime_day_utc)
        except ValueError as exc:
            raise RuntimeError("runtime_day_utc must be an ISO UTC date") from exc
        now = datetime.now(timezone.utc)
        if now.date() != day:
            raise RuntimeError("Runtime lease day does not match the host's current UTC day")
        next_midnight = datetime.combine(day + timedelta(days=1), datetime_time.min, tzinfo=timezone.utc)
        duration = min(int(runtime_seconds), max(1, int((next_midnight - now).total_seconds())))
        deadline_epoch = now.timestamp() + duration
        deadline_monotonic = time.monotonic() + duration
        try:
            self._launch(meta, paths)
        except Exception:
            self._stop_process(meta, paths)
            raise
        started = time.time()
        meta["started_at_epoch"] = started
        meta["stopped_at_epoch"] = None
        meta["runtime_deadline_epoch"] = deadline_epoch
        meta["runtime_deadline_monotonic"] = deadline_monotonic
        meta["runtime_boot_id"] = self._boot_id()
        meta["active_start_command_id"] = command_id
        meta["start_commands"][command_id] = {"status": "running", "started_at_epoch": started}
        self._write_meta(paths, meta)
        return {"status": "running", "started_at_epoch": started}

    def _stop_process(self, meta: dict[str, Any], paths: dict[str, Path]) -> None:
        pid = meta.get("pid")
        if self._process_alive(pid, meta.get("vm_id")):
            try:
                os.killpg(int(pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and self._process_alive(pid, meta.get("vm_id")):
                time.sleep(0.1)
            if self._process_alive(pid, meta.get("vm_id")):
                try:
                    os.killpg(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                kill_deadline = time.monotonic() + 5
                while time.monotonic() < kill_deadline and self._process_alive(pid, meta.get("vm_id")):
                    time.sleep(0.1)
                if self._process_alive(pid, meta.get("vm_id")):
                    raise RuntimeError(f"Firecracker process group for VM {meta['vm_id']} did not stop")
        if meta.get("network_attached"):
            network = meta.get("network") or {}
            remove_tenant_network(meta["vm_id"], meta["tap"], network.get("host_ip"))
        meta["network_attached"] = False
        meta["pid"] = None
        meta["status"] = "stopped"
        stopped = time.time()
        meta["stopped_at_epoch"] = stopped
        active_id = meta.get("active_start_command_id")
        if active_id and active_id in meta.get("start_commands", {}):
            meta["start_commands"][active_id] = {
                "status": "stopped",
                "started_at_epoch": meta.get("started_at_epoch"),
                "stopped_at_epoch": stopped,
            }
        meta["active_start_command_id"] = None
        meta["runtime_deadline_epoch"] = None
        meta["runtime_deadline_monotonic"] = None
        meta["runtime_boot_id"] = None
        self._write_meta(paths, meta)

    def stop(self, provider_id: str) -> dict:
        canonical = self._canonical_id(provider_id)
        meta, paths = self._read_meta(canonical)
        if meta.get("status") == "running" or self._process_alive(meta.get("pid"), meta.get("vm_id")):
            self._stop_process(meta, paths)
        elif meta.get("status") != "stopped":
            self._stop_process(meta, paths)
        else:
            meta["stopped_at_epoch"] = meta.get("stopped_at_epoch") or time.time()
            self._write_meta(paths, meta)
        return {"status": "stopped", "stopped_at_epoch": meta["stopped_at_epoch"]}

    def inspect(self, provider_id: str) -> dict:
        canonical = self._canonical_id(provider_id)
        meta, paths = self._read_meta(canonical)
        if meta.get("status") == "running" and self._process_alive(meta.get("pid"), meta.get("vm_id")) and paths["socket"].exists():
            try:
                state = self._api(paths["socket"], "GET", "/vm")
                if str(state.get("state", "")).lower() == "running":
                    return {
                        "status": "running",
                        "started_at_epoch": meta.get("started_at_epoch"),
                        "stopped_at_epoch": None,
                        "vmm_started_verified": True,
                    }
            except (OSError, RuntimeError, http.client.HTTPException):
                pass
        if meta.get("status") == "running":
            self._stop_process(meta, paths)
        return {
            "status": "stopped",
            "started_at_epoch": meta.get("started_at_epoch"),
            "stopped_at_epoch": meta.get("stopped_at_epoch"),
            "vmm_started_verified": False,
        }

    def storage_usage(self, provider_id: str) -> dict[str, Any]:
        _, paths = self._read_meta(provider_id)
        return self._read_ext4_usage(paths["disk"])

    def enforce_runtime_deadlines(self) -> list[str]:
        stopped: list[str] = []
        if not self.root.exists():
            return stopped
        now_epoch = time.time()
        now_monotonic = time.monotonic()
        boot_id = self._boot_id()
        for metadata_path in self.root.glob("*/meta.json"):
            try:
                vm_id = metadata_path.parent.name
                meta, paths = self._read_meta(vm_id)
                if meta.get("status") != "running":
                    continue
                if not self._process_alive(meta.get("pid"), meta.get("vm_id")):
                    self._stop_process(meta, paths)
                    stopped.append(vm_id)
                    continue
                deadline = meta.get("runtime_deadline_monotonic")
                if meta.get("runtime_boot_id") == boot_id and deadline is not None:
                    expired = now_monotonic >= float(deadline)
                else:
                    wall_deadline = meta.get("runtime_deadline_epoch")
                    expired = wall_deadline is None or now_epoch >= float(wall_deadline)
                if expired:
                    self._stop_process(meta, paths)
                    stopped.append(vm_id)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                # Corrupt state is not permission to kill an unrelated process.
                # Surface the failure in host logs; operator reconciliation is required.
                continue
        return stopped

    def delete(self, provider_id: str, remove_volume: bool = False) -> dict:
        canonical = self._canonical_id(provider_id)
        if remove_volume:
            raise RuntimeError(
                "Secure volume deletion is unavailable until per-tenant encryption and key destruction are implemented"
            )
        paths = self._paths(canonical)
        if not paths["meta"].exists():
            if paths["root"].exists() or paths["jailer"].exists():
                raise RuntimeError(
                    "Incomplete VM runtime state without metadata requires operator review"
                )
            return {
                "deleted": True,
                "already_deleted": True,
                "volume_removed": False,
                "secure_erasure": False,
            }
        meta, paths = self._read_meta(canonical)
        if meta.get("status") == "running" or self._process_alive(meta.get("pid"), meta.get("vm_id")):
            self._stop_process(meta, paths)
        elif meta.get("network_attached"):
            network = meta.get("network") or {}
            remove_tenant_network(meta["vm_id"], meta["tap"], network.get("host_ip"))
        for directory in (paths["jailer"], paths["root"]):
            if directory.exists():
                shutil.rmtree(directory)
        return {
            "deleted": True,
            "already_deleted": False,
            "volume_removed": True,
            "secure_erasure": False,
        }
