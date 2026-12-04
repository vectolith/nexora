from nexora_sdk import Nexora
client=Nexora("nx_live_replace_me")
vm=client.provision(name="worker-01",idempotency_key="first-worker")
print(vm)
