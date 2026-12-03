import httpx
class NexoraError(Exception): pass
class Nexora:
    def __init__(self,api_key,base_url="http://localhost:8000",timeout=30,transport=None): self.client=httpx.Client(base_url=base_url.rstrip("/"),headers={"Authorization":f"Bearer {api_key}"},timeout=timeout,transport=transport)
    def _request(self,method,path,**kwargs):
        r=self.client.request(method,path,**kwargs)
        if r.is_error: raise NexoraError(f"HTTP {r.status_code}: {r.text}")
        return r.json() if r.content else None
    def provision(self,name="nexora-vm",image="ubuntu-26.10",vcpus=2,memory_mib=2048,idempotency_key=None):
        import uuid
        return self._request("POST","/v1/vms",headers={"Idempotency-Key":idempotency_key or str(uuid.uuid4())},json={"name":name,"image":image,"vcpus":vcpus,"memory_mib":memory_mib})
    def list_vms(self,limit=50,offset=0): return self._request("GET",f"/v1/vms?limit={limit}&offset={offset}")
    def get_vm(self,vm_id): return self._request("GET",f"/v1/vms/{vm_id}")
    def start(self,vm_id): return self._request("POST",f"/v1/vms/{vm_id}/start")
    def stop(self,vm_id): return self._request("POST",f"/v1/vms/{vm_id}/stop")
    def restart(self,vm_id): return self._request("POST",f"/v1/vms/{vm_id}/restart")
    def delete(self,vm_id,remove_volume=False): return self._request("DELETE",f"/v1/vms/{vm_id}?remove_volume={str(remove_volume).lower()}")
    def usage(self,vm_id): return self._request("GET",f"/v1/vms/{vm_id}/usage")
    def events(self,vm_id,limit=50): return self._request("GET",f"/v1/vms/{vm_id}/events?limit={limit}")
    def tenant(self): return self._request("GET","/v1/tenant")
    def list_api_keys(self): return self._request("GET","/v1/api-keys")
    def create_api_key(self,label="sdk"): return self._request("POST","/v1/api-keys",json={"label":label})
    def revoke_api_key(self,key_id): return self._request("DELETE",f"/v1/api-keys/{key_id}")
    def all_events(self,limit=30,offset=0): return self._request("GET",f"/v1/events?limit={limit}&offset={offset}")
    def close(self): self.client.close()
    def __enter__(self): return self
    def __exit__(self,*exc): self.close()
