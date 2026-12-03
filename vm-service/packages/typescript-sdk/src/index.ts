export class NexoraError extends Error {}
export interface VMInput {name?:string;image?:string;vcpus?:number;memory_mib?:number}
export class Nexora {
 constructor(private apiKey:string,private baseUrl="http://localhost:8000"){}
 private async request<T>(method:string,path:string,body?:unknown,headers:Record<string,string>={}):Promise<T>{const r=await fetch(this.baseUrl.replace(/\/$/,"")+path,{method,headers:{Authorization:`Bearer ${this.apiKey}`,"Content-Type":"application/json",...headers},body:body===undefined?undefined:JSON.stringify(body)});if(!r.ok)throw new NexoraError(`HTTP ${r.status}: ${await r.text()}`);return r.status===204?undefined as T:await r.json() as T}
 provision(input:VMInput={},key=crypto.randomUUID()){return this.request("POST","/v1/vms",input,{"Idempotency-Key":key})}
 listVMs(limit=50,offset=0){return this.request("GET",`/v1/vms?limit=${limit}&offset=${offset}`)}
 getVM(id:string){return this.request("GET",`/v1/vms/${id}`)}
 start(id:string){return this.request("POST",`/v1/vms/${id}/start`)}
 stop(id:string){return this.request("POST",`/v1/vms/${id}/stop`)}
 restart(id:string){return this.request("POST",`/v1/vms/${id}/restart`)}
 delete(id:string,removeVolume=false){return this.request("DELETE",`/v1/vms/${id}?remove_volume=${removeVolume}`)}
 usage(id:string){return this.request("GET",`/v1/vms/${id}/usage`)}
 events(id:string,limit=50){return this.request("GET",`/v1/vms/${id}/events?limit=${limit}`)}
 tenant(){return this.request("GET","/v1/tenant")}
 listAPIKeys(){return this.request("GET","/v1/api-keys")}
 createAPIKey(label="sdk"){return this.request("POST","/v1/api-keys",{label})}
 revokeAPIKey(id:string){return this.request("DELETE",`/v1/api-keys/${id}`)}
 allEvents(limit=30,offset=0){return this.request("GET",`/v1/events?limit=${limit}&offset=${offset}`)}
}
