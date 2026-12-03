import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Settings:
    environment: str = os.getenv("NEXORA_ENV", "development")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./nexora.db")
    api_key_pepper: str = os.getenv("API_KEY_PEPPER", "development-only-change-this")
    admin_bootstrap_token: str = os.getenv("ADMIN_BOOTSTRAP_TOKEN", "")
    provider: str = os.getenv("PROVIDER", "disabled")
    host_agent_secret: str = os.getenv("HOST_AGENT_SHARED_SECRET", "")
    host_agent_enrollment_token: str = os.getenv("HOST_AGENT_ENROLLMENT_TOKEN", "")
    host_agent_tls_cert: str = os.getenv("HOST_AGENT_TLS_CERT", "")
    host_agent_tls_key: str = os.getenv("HOST_AGENT_TLS_KEY", "")
    host_agent_tls_ca: str = os.getenv("HOST_AGENT_TLS_CA", "")
    host_id_file: str = os.getenv("HOST_ID_FILE", "/var/lib/nexora/host-id")
    daily_runtime_seconds: int = int(os.getenv("VM_DAILY_RUNTIME_SECONDS", "43200"))
    api_rate_limit_per_minute: int = int(os.getenv("API_RATE_LIMIT_PER_MINUTE", "120"))
    disk_bytes: int = int(os.getenv("VM_DISK_BYTES", str(32 * 1024**3)))
    default_vcpus: int = int(os.getenv("VM_DEFAULT_VCPUS", "2"))
    default_memory_mib: int = int(os.getenv("VM_DEFAULT_MEMORY_MIB", "2048"))
    image_manifest: str = os.getenv("IMAGE_MANIFEST", "/etc/nexora/images.json")
    firecracker_bin: str = os.getenv("FIRECRACKER_BIN", "/usr/local/bin/firecracker")
    jailer_bin: str = os.getenv("JAILER_BIN", "/usr/local/bin/jailer")
    vm_root: str = os.getenv("VM_ROOT", "/var/lib/nexora/vms")
    jailer_root: str = os.getenv("JAILER_ROOT", "/srv/jailer")
    jailer_parent_cgroup: str = os.getenv("JAILER_PARENT_CGROUP", "system.slice/nexora-host-agent.service")
    host_uplink_interface: str = os.getenv("NEXORA_HOST_UPLINK", "")
    firecracker_uid: int = int(os.getenv("FIRECRACKER_UID", "1001"))
    firecracker_gid: int = int(os.getenv("FIRECRACKER_GID", "1001"))
    public_api_url: str = os.getenv("PUBLIC_API_URL", "http://localhost:8000")
    @property
    def production(self): return self.environment == "production"
settings = Settings()
