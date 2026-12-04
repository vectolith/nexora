"""Privileged KVM host worker for durable control-plane commands.

Run only on a dedicated hardened Linux KVM host. The control plane never receives
host root privileges; this worker claims one durable command, executes a fixed
allow-listed operation, and acknowledges it with a one-time claim token.
"""
from __future__ import annotations
import json
import os
import ssl
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from .config import settings
from .providers.firecracker import FirecrackerProvider


class HostAgent:
    def __init__(self, control_url=None, secret=None, provider=None, enrollment_token=None):
        self.url = (control_url or settings.public_api_url).rstrip("/")
        self.secret = secret or settings.host_agent_secret
        self.enrollment_token = enrollment_token or settings.host_agent_enrollment_token
        self.host_id: str | None = None
        self.provider = provider
        try: self.host_id = Path(settings.host_id_file).read_text().strip() or None
        except OSError: self.host_id = None

    def _ssl_context(self):
        if bool(settings.host_agent_tls_cert) != bool(settings.host_agent_tls_key):
            raise RuntimeError("HOST_AGENT_TLS_CERT and HOST_AGENT_TLS_KEY must be configured together")
        if settings.production and not (settings.host_agent_tls_cert and settings.host_agent_tls_key):
            raise RuntimeError("Production host-agent requests require a client certificate and private key (mTLS)")
        context = ssl.create_default_context(cafile=settings.host_agent_tls_ca or None)
        if settings.host_agent_tls_cert and settings.host_agent_tls_key:
            cert = Path(settings.host_agent_tls_cert).resolve(strict=True)
            key = Path(settings.host_agent_tls_key).resolve(strict=True)
            for path in (cert, key):
                if not path.is_file():
                    raise RuntimeError(f"Host-agent TLS credential is not a regular file: {path}")
            key_stat = key.stat()
            if key_stat.st_mode & 0o077:
                raise RuntimeError("Host-agent TLS private key must not be accessible to group or other users")
            if os.geteuid() == 0 and key_stat.st_uid != 0:
                raise RuntimeError("Host-agent TLS private key must be owned by root")
            context.load_cert_chain(str(cert), str(key))
        return context

    def _request(self, method: str, path: str, payload: dict | None = None, extra_headers: dict | None = None):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.secret}
        headers.update(extra_headers or {})
        request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        context = self._ssl_context()
        try:
            with urllib.request.urlopen(request, timeout=15, context=context) as response:
                if response.status == 204: return None
                body = response.read()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            raise RuntimeError(f"Control plane returned HTTP {exc.code}: {body[:1000]}") from exc

    @staticmethod
    def _memory_mib(field: str) -> int:
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith(field + ":"):
                    return int(line.split()[1]) // 1024
        except (OSError, ValueError, IndexError):
            pass
        return 0

    def heartbeat(self):
        try:
            disk = shutil.disk_usage(settings.jailer_root)
            disk_total, disk_available = disk.total, disk.free
        except OSError:
            disk_total, disk_available = 0, 0
        payload = {
            "name": os.uname().nodename,
            "cpu_total": os.cpu_count() or 0,
            "memory_total_mib": self._memory_mib("MemTotal"),
            "memory_available_mib": self._memory_mib("MemAvailable"),
            "disk_total_bytes": disk_total,
            "disk_available_bytes": disk_available,
        }
        extra = {"X-Enrollment-Token": self.enrollment_token} if not self.host_id else {}
        result = self._request("POST", "/v1/host/heartbeat", payload, extra_headers=extra)
        self.host_id = result["host_id"]
        host_id_path = Path(settings.host_id_file)
        host_id_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = host_id_path.with_suffix(".tmp")
        temporary.write_text(self.host_id + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, host_id_path)
        return result

    def claim(self):
        if not self.host_id:
            raise RuntimeError("Host must heartbeat before claiming commands")
        query = urllib.parse.urlencode({"host_id": self.host_id})
        return self._request("GET", "/v1/host/commands/next?" + query)

    def execute(self, command: dict) -> dict:
        if self.provider is None:
            raise RuntimeError("Firecracker executor has not been initialized")
        action, vm_id, payload = command["action"], command["vm_id"], command.get("payload", {})
        if action == "provision":
            provider_id = self.provider.provision(vm_id, payload["image"], payload["vcpus"], payload["memory_mib"], payload["disk_bytes"])
            state = self.provider.inspect(vm_id)
            return {"provider_id": provider_id,
                    "verification_started_at_epoch": state.get("started_at_epoch"),
                    "verification_stopped_at_epoch": state.get("stopped_at_epoch"),
                    "vmm_started_verified": state.get("vmm_started_verified", False)}
        if action == "start": return self.provider.start(vm_id, int(payload["runtime_seconds"]), payload["runtime_day_utc"], command["command_id"])
        if action == "stop": return self.provider.stop(vm_id)
        if action == "inspect": return self.provider.inspect(vm_id)
        if action == "storage_usage": return self.provider.storage_usage(vm_id)
        if action == "delete": return self.provider.delete(vm_id, bool(payload.get("remove_volume", False)))
        raise RuntimeError(f"Unsupported host command action: {action!r}")

    def acknowledge(self, command: dict, success: bool, result: dict | None = None, error: str | None = None):
        query = urllib.parse.urlencode({"host_id": self.host_id})
        payload = {"claim_token": command["claim_token"], "success": success,
                   "result": result or {}, "error": (error or "")[:2000] if not success else None}
        return self._request("POST", f"/v1/host/commands/{command['command_id']}/ack?{query}", payload)

    def run_once(self):
        self.heartbeat()
        command = self.claim()
        if not command:
            return False
        try:
            result = self.execute(command)
            self.acknowledge(command, True, result=result)
        except Exception as exc:
            failure_result = {}
            try:
                state = self.provider.inspect(command["vm_id"])
                if command["action"] == "provision":
                    failure_result = {"provider_id": command["vm_id"],
                                      "verification_started_at_epoch": state.get("started_at_epoch"),
                                      "verification_stopped_at_epoch": state.get("stopped_at_epoch"),
                                      "vmm_started_verified": state.get("vmm_started_verified", False),
                                      "status": state.get("status")}
                else:
                    failure_result = state
            except Exception:
                pass
            self.acknowledge(command, False, result=failure_result,
                             error=f"{type(exc).__name__}: {exc}")
        return True

    def run(self):
        if len(self.secret) < 32:
            raise RuntimeError("HOST_AGENT_SHARED_SECRET must be a unique secret of at least 32 characters per host")
        if len(self.enrollment_token) < 32 and not self.host_id:
            raise RuntimeError("HOST_AGENT_ENROLLMENT_TOKEN must be at least 32 characters for first-time host enrollment")
        if settings.production and not self.url.startswith("https://"):
            raise RuntimeError("Production host-agent communication requires HTTPS")
        if settings.production:
            self._ssl_context()
        self.provider = self.provider or FirecrackerProvider()
        interval = max(1, int(os.getenv("HOST_AGENT_POLL_SECONDS", "2")))
        while True:
            try:
                self.run_once()
            except Exception as exc:
                print(json.dumps({"level": "error", "event": "host_agent_loop_failed", "error": str(exc)}), flush=True)
            time.sleep(interval)


if __name__ == "__main__":
    HostAgent().run()
