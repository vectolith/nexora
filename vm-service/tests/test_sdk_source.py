from pathlib import Path
def test_python_sdk_has_lifecycle_methods():
 s=Path("packages/python-sdk/nexora_sdk/__init__.py").read_text();
 for method in ["provision","list_vms","get_vm","start","stop","restart","delete","usage","events"]: assert f"def {method}(" in s
def test_typescript_sdk_has_lifecycle_methods():
 s=Path("packages/typescript-sdk/src/index.ts").read_text();
 for method in ["provision(","listVMs(","getVM(","start(","stop(","restart(","delete(","usage(","events("]: assert method in s
