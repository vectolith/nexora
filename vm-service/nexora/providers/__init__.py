from .firecracker import FirecrackerProvider
from .remote import RemoteHostProvider


def get_provider(settings):
    if settings.provider == "disabled":
        if settings.production:
            raise RuntimeError("Production cannot start with VM execution disabled")
        return None
    if settings.provider == "remote":
        if not settings.production:
            raise RuntimeError("Remote KVM host execution is enabled only in production")
        return RemoteHostProvider()
    raise RuntimeError(f"Unsupported provider configuration: {settings.provider!r}")
