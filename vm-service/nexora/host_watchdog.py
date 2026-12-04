"""Independent host-local runtime enforcement process."""
import json
import time
from .providers.firecracker import FirecrackerProvider


def run_once(provider=None):
    executor = provider or FirecrackerProvider()
    return executor.enforce_runtime_deadlines()


def run():
    provider = FirecrackerProvider()
    while True:
        try:
            stopped = provider.enforce_runtime_deadlines()
            if stopped:
                print(json.dumps({"level": "warning", "event": "runtime_budget_exhausted", "vm_ids": stopped}), flush=True)
        except Exception as exc:
            print(json.dumps({"level": "error", "event": "runtime_watchdog_failed", "error": str(exc)}), flush=True)
        time.sleep(0.1)


if __name__ == "__main__":
    run()
