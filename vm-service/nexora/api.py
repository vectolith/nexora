import hashlib, hmac, json, secrets, time, logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.responses import JSONResponse, FileResponse, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session
from sqlalchemy import select, update, or_, func
from .config import settings
from .db import Base, engine, get_db
from .models import Tenant, APIKey, VM, VMEvent, RuntimeSession, IdempotencyRecord, AuditLog, Host, HostCommand
from .security import hash_password, verify_password, issue_api_key, current_tenant, require_admin
from .providers import get_provider
from .runtime import remaining_seconds, open_session, close_session, utcnow
from .scheduler import _record_measurement, _validate_measurement
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from fastapi.staticfiles import StaticFiles
logger = logging.getLogger(__name__)
requests_total=Counter("nexora_requests_total","API requests",["method","path"])
provider=None

@asynccontextmanager
async def lifespan(app):
    global provider
    if settings.production:
        if settings.database_url.startswith("sqlite"): raise RuntimeError("Production requires PostgreSQL")
        if len(settings.api_key_pepper)<32 or len(settings.host_agent_enrollment_token)<32: raise RuntimeError("Production API and host enrollment secrets must be at least 32 characters")
        if settings.provider!="remote": raise RuntimeError("Production API must use PROVIDER=remote; KVM execution belongs to the host agent")
    provider=get_provider(settings)
    if not settings.production:
        Base.metadata.create_all(bind=engine)
    try:
        yield
    finally:
        provider=None

app=FastAPI(title="Nexora API",version="1.0.0",description="Multi-tenant VMaaS control plane",lifespan=lifespan)
dashboard_dir=Path(__file__).resolve().parent.parent / "apps" / "dashboard"
app.mount("/static", StaticFiles(directory=str(dashboard_dir), check_dir=False), name="static")
app.mount("/dashboard", StaticFiles(directory=str(dashboard_dir), html=True, check_dir=False), name="dashboard")

@app.get("/", include_in_schema=False)
def dashboard_home():
    index_file = dashboard_dir / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=404,
            detail="Dashboard assets are not built; use the API documentation or deploy the dashboard bundle.",
        )
    return FileResponse(index_file)
@app.middleware("http")
async def metrics(request:Request,call_next):
    start=time.monotonic(); response=await call_next(request); requests_total.labels(request.method,request.url.path).inc()
    response.headers["X-Process-Time-Ms"]=str(round((time.monotonic()-start)*1000,2))
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/v1/"): response.headers["Cache-Control"]="no-store"
    if request.url.path=="/" or request.url.path.startswith("/dashboard") or request.url.path.startswith("/static/"):
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
    return response
@app.exception_handler(Exception)
async def unhandled(request,exc):
    return JSONResponse(status_code=500,content={"error":{"code":"internal_error","message":"An internal error occurred"}})
class RegisterIn(BaseModel): name:str=Field(min_length=2,max_length=120); email:str=Field(min_length=5,max_length=255); password:str=Field(min_length=12,max_length=256)
class LoginIn(BaseModel): email:str=Field(min_length=5,max_length=255); password:str=Field(min_length=1,max_length=256)
class KeyIn(BaseModel): label:str=Field(default="default",max_length=80)
class VMIn(BaseModel): name:str=Field(default="nexora-vm",max_length=120); image:str=Field(default="ubuntu-26.10",min_length=1,max_length=120); vcpus:int=Field(default=2,ge=1,le=8); memory_mib:int=Field(default=2048,ge=512,le=16384)
class HostHeartbeatIn(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    cpu_total:int=Field(default=0,ge=0)
    memory_total_mib:int=Field(default=0,ge=0)
    memory_available_mib:int=Field(default=0,ge=0)
    disk_total_bytes:int=Field(default=0,ge=0)
    disk_available_bytes:int=Field(default=0,ge=0)
class HostAckIn(BaseModel): claim_token:str=Field(min_length=32,max_length=128); success:bool; result:dict=Field(default_factory=dict); error:str|None=Field(default=None,max_length=2000)
class TenantStatusIn(BaseModel): active:bool
def event(db,tenant_id,vm_id,kind,detail=None): db.add(VMEvent(tenant_id=tenant_id,vm_id=vm_id,event_type=kind,detail=json.dumps(detail or {})))
def audit(db,tenant_id,action,resource=None): db.add(AuditLog(actor_tenant_id=tenant_id,action=action,resource_id=resource))
def mark_host_command_applied(db,result):
    command_id=result.get("_host_command_id") if isinstance(result,dict) else None
    if command_id:
        command=db.get(HostCommand,command_id)
        if command: command.applied_at=utcnow()
def owned_vm(db,tenant,vm_id):
    vm=db.scalar(select(VM).where(VM.id==vm_id,VM.tenant_id==tenant.id,VM.deleted_at.is_(None)))
    if not vm: raise HTTPException(404,"VM not found")
    return vm
@app.get("/health")
def health(db:Session=Depends(get_db)):
    cutoff=utcnow()-timedelta(seconds=30)
    online_hosts=db.scalar(select(func.count()).select_from(Host).where(Host.status=="online",Host.last_seen_at>=cutoff)) or 0
    return {"status":"ok","environment":settings.environment,"provider":settings.provider,
            "online_kvm_hosts":online_hosts,"vm_execution_available":settings.provider=="remote" and online_hosts>0}
@app.get("/ready")
def ready(db:Session=Depends(get_db)):
    try: db.execute(select(1)); return {"status":"ready","database":"ok"}
    except Exception: raise HTTPException(503,"Database unavailable")
@app.get("/metrics")
def metrics_endpoint(): return JSONResponse(content=generate_latest().decode(),media_type=CONTENT_TYPE_LATEST)
@app.post("/v1/tenants/register",status_code=201)
def register(data:RegisterIn,db:Session=Depends(get_db)):
    if db.scalar(select(Tenant).where(Tenant.email==data.email.lower())): raise HTTPException(409,"Email already registered")
    tenant=Tenant(name=data.name,email=data.email.lower(),password_hash=hash_password(data.password)); db.add(tenant); db.flush()
    raw,digest=issue_api_key(); db.add(APIKey(tenant_id=tenant.id,key_hash=digest,prefix=raw[:16])); audit(db,tenant.id,"tenant.register"); db.commit()
    return {"tenant_id":tenant.id,"name":tenant.name,"api_key":raw,"warning":"Copy this API key now; it cannot be retrieved later."}
@app.post("/v1/tenants/login")
def login(data:LoginIn,db:Session=Depends(get_db)):
    tenant=db.scalar(select(Tenant).where(Tenant.email==data.email.lower()))
    if not tenant or not verify_password(data.password,tenant.password_hash): raise HTTPException(401,"Invalid credentials")
    raw,digest=issue_api_key(); db.add(APIKey(tenant_id=tenant.id,key_hash=digest,prefix=raw[:16],label="login-issued")); db.commit(); return {"api_key":raw}
@app.get("/v1/tenant")
def profile(t:Tenant=Depends(current_tenant)): return {"id":t.id,"name":t.name,"email":t.email,"role":t.role,"created_at":t.created_at}
@app.get("/v1/api-keys")
def list_keys(t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    return [{"id":k.id,"label":k.label,"prefix":k.prefix,"revoked":k.revoked,"created_at":k.created_at} for k in db.scalars(select(APIKey).where(APIKey.tenant_id==t.id)).all()]
@app.post("/v1/api-keys",status_code=201)
def create_key(data:KeyIn,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    raw,digest=issue_api_key(); row=APIKey(tenant_id=t.id,label=data.label,key_hash=digest,prefix=raw[:16]); db.add(row); db.commit(); return {"id":row.id,"api_key":raw,"warning":"Copy this key now."}
@app.delete("/v1/api-keys/{key_id}")
def revoke_key(key_id:str,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    row=db.scalar(select(APIKey).where(APIKey.id==key_id,APIKey.tenant_id==t.id));
    if not row: raise HTTPException(404,"API key not found")
    row.revoked=True; db.commit(); return {"revoked":True}
@app.post("/v1/vms",status_code=201)
def provision(data:VMIn,request:Request,response:Response,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db),idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    if provider is None: raise HTTPException(503,"VM execution is unavailable: this control-plane environment has no configured KVM host")
    if not idempotency_key: raise HTTPException(400,"Idempotency-Key header is required")
    if len(idempotency_key)>128: raise HTTPException(400,"Idempotency-Key too long")
    # Serialize provisioning per tenant on PostgreSQL. The unique idempotency constraint
    # remains the final guard if two requests race at the database boundary.
    db.execute(select(Tenant).where(Tenant.id==t.id).with_for_update())
    digest=hashlib.sha256(data.model_dump_json().encode()).hexdigest(); old=db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.tenant_id==t.id,IdempotencyRecord.key==idempotency_key))
    if old:
        if old.request_hash!=digest: raise HTTPException(409,"Idempotency key reused with different request")
        vm=owned_vm(db,t,old.resource_id)
        if vm.state not in ("provisioning", "failed"):
            response.status_code=200
            return {"vm":vm_dict(vm),"idempotent_replay":True}
    else:
        if db.scalar(select(VM).where(VM.tenant_id==t.id,VM.deleted_at.is_(None))): raise HTTPException(409,"One VM per tenant is currently supported")
        vm=VM(tenant_id=t.id,name=data.name,image=data.image,vcpus=data.vcpus,memory_mib=data.memory_mib,disk_bytes=settings.disk_bytes,state="provisioning")
        db.add(vm); db.flush()
        db.add(IdempotencyRecord(tenant_id=t.id,key=idempotency_key,request_hash=digest,resource_id=vm.id))
        event(db,t.id,vm.id,"vm.provisioning",{"provider":settings.provider}); audit(db,t.id,"vm.provision",vm.id)
        db.commit()  # Persist VM identity before dispatch so retries reuse the same host resource ID.
    try:
        provision_result=provider.provision(vm.id,data.image,data.vcpus,data.memory_mib,settings.disk_bytes)
        if settings.provider=="remote" and not provision_result.get("vmm_started_verified"):
            raise RuntimeError("Host did not confirm Firecracker VMM boot")
        db.execute(select(Tenant).where(Tenant.id==t.id).with_for_update())
        vm=db.scalar(select(VM).where(VM.id==vm.id,VM.tenant_id==t.id).with_for_update().execution_options(populate_existing=True))
        pid=provision_result.get("provider_id") if isinstance(provision_result,dict) else provision_result
        verification_start=provision_result.get("verification_started_at_epoch") if isinstance(provision_result,dict) else None
        verification_stop=provision_result.get("verification_stopped_at_epoch") if isinstance(provision_result,dict) else None
        command_id=provision_result.get("_host_command_id") if isinstance(provision_result,dict) else None
        command=db.get(HostCommand,command_id) if command_id else None
        if not command or not command.applied_at:
            vm.provider_id=pid
            if settings.provider == "remote": vm.host_id, _ = pid.split(":", 1)
            if verification_start is not None and verification_stop is not None:
                open_session(db,vm.id,t.id,_host_timestamp(verification_start))
                close_session(db,vm.id,_host_timestamp(verification_stop))
            vm.state="stopped"; event(db,t.id,vm.id,"vm.provisioned",{"provider":settings.provider})
            mark_host_command_applied(db,provision_result)
        db.commit()
    except Exception as exc:
        db.rollback()
        current=db.scalar(select(VM).where(VM.id==vm.id,VM.tenant_id==t.id,VM.deleted_at.is_(None)))
        if current and current.state=="provisioning":
            current.state="failed"
            event(db,t.id,current.id,"vm.provision_failed",{"error":str(exc)[:500]})
            db.commit()
        raise HTTPException(503,"Provisioning command remains durable or failed on the assigned KVM host; retry with the same Idempotency-Key")
    return {"vm":vm_dict(vm)}
def vm_dict(vm): return {"id":vm.id,"name":vm.name,"image":vm.image,"state":vm.state,"vcpus":vm.vcpus,"memory_mib":vm.memory_mib,"disk_bytes":vm.disk_bytes,"disk_used_bytes":vm.disk_used_bytes if vm.disk_usage_measured_at else None,"disk_usage_measured_at":vm.disk_usage_measured_at,"created_at":vm.created_at}
@app.get("/v1/vms")
def list_vms(limit:int=50,offset:int=0,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    if limit<1 or limit>100 or offset<0: raise HTTPException(422,"Invalid pagination")
    rows=db.scalars(select(VM).where(VM.tenant_id==t.id,VM.deleted_at.is_(None)).order_by(VM.created_at.desc()).limit(limit).offset(offset)).all(); return {"items":[vm_dict(v) for v in rows],"limit":limit,"offset":offset}
@app.get("/v1/vms/{vm_id}")
def get_vm(vm_id:str,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    vm=owned_vm(db,t,vm_id); return vm_dict(vm)
def _host_timestamp(value):
    return datetime.fromtimestamp(float(value),timezone.utc) if value is not None else utcnow()

def reconcile_vm_from_host(db,tenant,vm,result):
    inspection_id=result.get("_host_command_id") if isinstance(result,dict) else None
    inspection=db.get(HostCommand,inspection_id) if inspection_id else None
    status=result.get("status")
    started=result.get("started_at_epoch"); stopped=result.get("stopped_at_epoch")
    if status=="running":
        active=db.scalar(select(RuntimeSession).where(RuntimeSession.vm_id==vm.id,RuntimeSession.ended_at.is_(None)))
        if not active and started is not None: open_session(db,vm.id,tenant.id,_host_timestamp(started))
        vm.state="running"
    elif status=="stopped":
        active=db.scalar(select(RuntimeSession).where(RuntimeSession.vm_id==vm.id,RuntimeSession.ended_at.is_(None)))
        if active and stopped is not None:
            close_session(db,vm.id,_host_timestamp(stopped))
        elif not active and started is not None and stopped is not None:
            start_time=_host_timestamp(started)
            sessions=db.scalars(select(RuntimeSession).where(RuntimeSession.vm_id==vm.id)).all()
            already_recorded=any(abs((row.started_at.replace(tzinfo=timezone.utc) if row.started_at.tzinfo is None else row.started_at).timestamp()-float(started))<0.5 for row in sessions)
            if not already_recorded:
                open_session(db,vm.id,tenant.id,start_time); close_session(db,vm.id,_host_timestamp(stopped))
        vm.state="stopped"
    else:
        raise HTTPException(409,"Host reports that the VM is still starting; retry shortly")
    if inspection:
        db.execute(update(HostCommand).where(HostCommand.vm_id==vm.id,HostCommand.status.in_(["succeeded","failed"]),
                                               HostCommand.applied_at.is_(None),HostCommand.created_at<=inspection.created_at)
                   .values(applied_at=utcnow()))
    else:
        mark_host_command_applied(db,result)

def lifecycle(vm_id,t,db,action):
    db.execute(select(Tenant).where(Tenant.id==t.id).with_for_update())
    vm=db.scalar(select(VM).where(VM.id==vm_id,VM.tenant_id==t.id,VM.deleted_at.is_(None)).with_for_update())
    if not vm: raise HTTPException(404,"VM not found")
    if vm.state in ("provisioning", "failed"): raise HTTPException(409,"VM is not ready for lifecycle operations")
    try:
        if settings.provider=="remote":
            actual=provider.inspect(vm.provider_id)
            reconcile_vm_from_host(db,t,vm,actual)
            db.flush()
        if action in ("start","restart"):
            if action=="restart" and vm.state=="running":
                stopped=provider.stop(vm.provider_id); close_session(db,vm.id,_host_timestamp(stopped.get("stopped_at_epoch")))
                vm.state="stopped"; mark_host_command_applied(db,stopped); db.flush()
            runtime_now=utcnow()
            remaining=remaining_seconds(db,t.id,settings.daily_runtime_seconds,runtime_now)
            if remaining<=0: raise HTTPException(429,"Daily VM runtime allowance exhausted")
            result=provider.start(vm.provider_id, runtime_seconds=remaining, runtime_day_utc=runtime_now.date().isoformat()) if settings.provider=="remote" else provider.start(vm.provider_id)
            if result.get("status") != "running":
                reconcile_vm_from_host(db,t,vm,result)
                event(db,t.id,vm.id,"vm.start_not_running",result); audit(db,t.id,"vm.start_not_running",vm.id); db.commit()
                if remaining_seconds(db,t.id,settings.daily_runtime_seconds)<=0:
                    raise HTTPException(429,"VM runtime allowance was exhausted before the start command was acknowledged")
                raise HTTPException(503,"Host did not confirm that the VM remained running")
            vm.state="running"; open_session(db,vm.id,t.id,_host_timestamp(result.get("started_at_epoch"))); mark_host_command_applied(db,result)
        elif action=="stop": result=provider.stop(vm.provider_id); close_session(db,vm.id,_host_timestamp(result.get("stopped_at_epoch"))); vm.state="stopped"; mark_host_command_applied(db,result)
        else: raise HTTPException(400,"Unsupported action")
        event(db,t.id,vm.id,"vm."+action,result); audit(db,t.id,"vm."+action,vm.id); db.commit(); return {"vm":vm_dict(vm),"runtime_remaining_seconds":remaining_seconds(db,t.id,settings.daily_runtime_seconds)}
    except HTTPException: db.rollback(); raise
    except Exception: db.rollback(); raise HTTPException(503,f"VM {action} could not be completed; retry the operation after checking host health")
@app.post("/v1/vms/{vm_id}/start")
def start_vm(vm_id,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)): return lifecycle(vm_id,t,db,"start")
@app.post("/v1/vms/{vm_id}/stop")
def stop_vm(vm_id,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)): return lifecycle(vm_id,t,db,"stop")
@app.post("/v1/vms/{vm_id}/restart")
def restart_vm(vm_id,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)): return lifecycle(vm_id,t,db,"restart")
def release_host_reservation(db, vm):
    if not vm.host_id: return
    host=db.scalar(select(Host).where(Host.id==vm.host_id).with_for_update())
    if not host: return
    host.vcpus_reserved=max(0,int(host.vcpus_reserved or 0)-int(vm.vcpus or 0))
    host.memory_reserved_mib=max(0,int(host.memory_reserved_mib or 0)-int(vm.memory_mib or 0))
    host.disk_reserved_bytes=max(0,int(host.disk_reserved_bytes or 0)-int(vm.disk_bytes or 0))
@app.delete("/v1/vms/{vm_id}")
def delete_vm(vm_id:str,remove_volume:bool=False,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    if remove_volume:
        raise HTTPException(409,"Secure volume deletion is unavailable until encrypted per-tenant volume keys and verified key destruction are implemented; omit remove_volume to delete the VM and unlink its local disk")
    db.execute(select(Tenant).where(Tenant.id==t.id).with_for_update())
    vm=db.scalar(select(VM).where(VM.id==vm_id,VM.tenant_id==t.id,VM.deleted_at.is_(None)).with_for_update())
    if not vm: raise HTTPException(404,"VM not found")
    if vm.state=="provisioning": raise HTTPException(409,"VM provisioning is still in progress; delete after it completes or is marked failed")
    result={"deleted":True,"volume_removed":False,"secure_erasure":False}
    if vm.provider_id:
        try:
            provider_result=provider.delete(vm.provider_id,False)
            if isinstance(provider_result,dict): result.update(provider_result)
        except Exception:
            db.rollback()
            raise HTTPException(503,"VM deletion could not be completed; volume data has not been confirmed removed")
    elif vm.state!="failed":
        db.rollback()
        raise HTTPException(409,"VM has no host allocation to delete")
    if vm.state=="running": close_session(db,vm.id)
    release_host_reservation(db,vm)
    vm.state="deleted"; vm.deleted_at=utcnow()
    event(db,t.id,vm.id,"vm.deleted",{"volume_removed":bool(result.get("volume_removed",False)),"secure_erasure":bool(result.get("secure_erasure",False))})
    audit(db,t.id,"vm.delete",vm.id); db.commit()
    return {"deleted":True,"volume_removed":bool(result.get("volume_removed",False)),"secure_erasure":bool(result.get("secure_erasure",False))}
@app.get("/v1/vms/{vm_id}/usage")
def usage(vm_id:str,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    db.execute(select(Tenant).where(Tenant.id==t.id).with_for_update())
    vm=db.scalar(select(VM).where(VM.id==vm_id,VM.tenant_id==t.id,VM.deleted_at.is_(None)).with_for_update())
    if not vm: raise HTTPException(404,"VM not found")
    storage=None; storage_percent=None; measurement="not_available: no remote KVM host is configured"
    if settings.provider=="remote" and provider is not None and vm.provider_id:
        try:
            result=provider.storage_usage(vm.provider_id)
            used, percent=_validate_measurement(result, vm.disk_bytes)
            _record_measurement(db, vm, used, percent, utcnow())
            storage=used; storage_percent=percent
            measurement=result.get("measurement","host_ext4_superblock")
            mark_host_command_applied(db,result)
            db.commit()
        except Exception:
            logger.exception("host_storage_measurement_failed", extra={"vm_id":vm_id,"tenant_id":t.id})
            db.rollback()
            storage=None; storage_percent=None; measurement="unavailable: host storage measurement failed"
    now=utcnow(); rem=remaining_seconds(db,t.id,settings.daily_runtime_seconds,now)
    return {"utc_day":now.date().isoformat(),"runtime_limit_seconds":settings.daily_runtime_seconds,"runtime_remaining_seconds":rem,
            "runtime_used_seconds":settings.daily_runtime_seconds-rem,"storage_limit_bytes":vm.disk_bytes,
            "storage_used_bytes":storage,"storage_percent":storage_percent,"storage_measurement":measurement}
@app.get("/v1/vms/{vm_id}/events")
def events(vm_id:str,limit:int=50,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    owned_vm(db,t,vm_id); rows=db.scalars(select(VMEvent).where(VMEvent.tenant_id==t.id,VMEvent.vm_id==vm_id).order_by(VMEvent.created_at.desc()).limit(min(max(limit,1),100))).all(); return [{"id":e.id,"type":e.event_type,"detail":json.loads(e.detail),"created_at":e.created_at} for e in rows]
@app.get("/v1/events")
def tenant_events(limit:int=30,offset:int=0,t:Tenant=Depends(current_tenant),db:Session=Depends(get_db)):
    limit=min(max(limit,1),100); offset=max(offset,0)
    query=select(VMEvent).where(VMEvent.tenant_id==t.id)
    total=db.scalar(select(func.count()).select_from(VMEvent).where(VMEvent.tenant_id==t.id)) or 0
    rows=db.scalars(query.order_by(VMEvent.created_at.desc()).limit(limit).offset(offset)).all()
    return {"items":[{"id":e.id,"vm_id":e.vm_id,"event_type":e.event_type,"detail":json.loads(e.detail),"created_at":e.created_at} for e in rows],"total":total,"limit":limit,"offset":offset}
@app.get("/v1/admin/tenants")
def admin_tenants(t:Tenant=Depends(require_admin),db:Session=Depends(get_db)):
    return [{"id":x.id,"name":x.name,"email":x.email,"active":x.active} for x in db.scalars(select(Tenant)).all()]
@app.patch("/v1/admin/tenants/{tenant_id}")
def admin_set_tenant_status(tenant_id:str,data:TenantStatusIn,actor:Tenant=Depends(require_admin),db:Session=Depends(get_db)):
    target=db.get(Tenant,tenant_id)
    if not target: raise HTTPException(404,"Tenant not found")
    if target.id==actor.id and not data.active: raise HTTPException(409,"Administrators cannot suspend their own account")
    if not data.active:
        active_vms=db.scalar(select(func.count()).select_from(VM).where(
            VM.tenant_id==target.id,VM.deleted_at.is_(None),VM.state.in_(("running","provisioning")))) or 0
        if active_vms: raise HTTPException(409,"Stop or reconcile all running/provisioning VMs before suspending this tenant")
    if target.active != data.active:
        target.active=data.active
        audit(db,actor.id,"tenant.activate" if data.active else "tenant.suspend",target.id)
        db.commit()
    return {"id":target.id,"name":target.name,"email":target.email,"active":target.active}

@app.get("/v1/admin/hosts")
def admin_hosts(t:Tenant=Depends(require_admin),db:Session=Depends(get_db)):
    return [{"id":h.id,"name":h.name,"status":h.status,"cpu_total":h.cpu_total,"vcpus_reserved":h.vcpus_reserved,
             "memory_total_mib":h.memory_total_mib,"memory_available_mib":h.memory_available_mib,
             "memory_reserved_mib":h.memory_reserved_mib,"disk_total_bytes":h.disk_total_bytes,
             "disk_available_bytes":h.disk_available_bytes,"disk_reserved_bytes":h.disk_reserved_bytes,
             "last_seen_at":h.last_seen_at} for h in db.scalars(select(Host)).all()]
@app.get("/v1/admin/host-commands")
def admin_host_commands(limit:int=100,t:Tenant=Depends(require_admin),db:Session=Depends(get_db)):
    rows=db.scalars(select(HostCommand).order_by(HostCommand.created_at.desc()).limit(min(max(limit,1),500))).all()
    return [{"id":row.id,"host_id":row.host_id,"vm_id":row.vm_id,"action":row.action,"status":row.status,
             "attempts":row.attempts,"error":row.error,"created_at":row.created_at,"completed_at":row.completed_at} for row in rows]
@app.get("/v1/admin/audit-logs")
def admin_audit_logs(limit:int=100,t:Tenant=Depends(require_admin),db:Session=Depends(get_db)):
    rows=db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(max(limit,1),500))).all()
    return [{"id":row.id,"actor_tenant_id":row.actor_tenant_id,"action":row.action,"resource_id":row.resource_id,
             "detail":json.loads(row.detail),"created_at":row.created_at} for row in rows]
def _host_token(authorization):
    token=authorization.removeprefix("Bearer ") if authorization and authorization.startswith("Bearer ") else ""
    if len(token)<32: raise HTTPException(401,"Host identity credential is missing or too short")
    return hashlib.sha256((token + settings.api_key_pepper).encode()).hexdigest()

def _authorize_host(db,host_id,authorization):
    host=db.get(Host,host_id)
    supplied=_host_token(authorization)
    if not host or not host.secret_hash or not hmac.compare_digest(supplied,host.secret_hash):
        raise HTTPException(403,"Host identity authentication failed")
    return host

@app.post("/v1/host/heartbeat")
def host_heartbeat(payload:HostHeartbeatIn,authorization:str|None=Header(default=None),enrollment_token:str|None=Header(default=None,alias="X-Enrollment-Token"),db:Session=Depends(get_db)):
    name=payload.name
    token_hash=_host_token(authorization)
    duplicate_secret=db.scalar(select(Host.id).where(Host.secret_hash==token_hash,Host.name!=name).limit(1))
    if duplicate_secret: raise HTTPException(409,"Each KVM host must use a unique identity secret")
    host=db.scalar(select(Host).where(Host.name==name))
    if host:
        if host.secret_hash and not hmac.compare_digest(token_hash,host.secret_hash): raise HTTPException(403,"Host identity authentication failed")
        if not host.secret_hash:
            if not enrollment_token or not hmac.compare_digest(enrollment_token,settings.host_agent_enrollment_token): raise HTTPException(403,"Host enrollment token required")
            host.secret_hash=token_hash
    else:
        if not settings.host_agent_enrollment_token or not enrollment_token or not hmac.compare_digest(enrollment_token,settings.host_agent_enrollment_token): raise HTTPException(403,"Valid host enrollment token required")
        host=Host(name=name,secret_hash=token_hash); db.add(host)
    host.status="online"; host.cpu_total=payload.cpu_total; host.memory_total_mib=payload.memory_total_mib; host.memory_available_mib=payload.memory_available_mib; host.disk_total_bytes=payload.disk_total_bytes; host.disk_available_bytes=payload.disk_available_bytes; host.last_seen_at=utcnow(); db.commit(); return {"host_id":host.id,"accepted":True}

@app.get("/v1/host/commands/next")
def host_next_command(host_id:str,authorization:str|None=Header(default=None),db:Session=Depends(get_db)):
    host=_authorize_host(db,host_id,authorization)
    last_seen = host.last_seen_at.replace(tzinfo=timezone.utc) if host and host.last_seen_at and host.last_seen_at.tzinfo is None else (host.last_seen_at if host else None)
    if not host or host.status!="online" or not last_seen or last_seen < utcnow()-timedelta(seconds=30): raise HTTPException(403,"Host is not registered and online")
    now=utcnow(); expired=now-timedelta(minutes=5)
    active_claim=db.scalar(select(HostCommand.id).where(HostCommand.host_id==host_id,HostCommand.status=="claimed",HostCommand.claimed_at>=expired).limit(1))
    if active_claim: return Response(status_code=204)
    candidate=db.scalar(select(HostCommand).where(HostCommand.host_id==host_id,
        or_(HostCommand.status=="pending",(HostCommand.status=="claimed") & (HostCommand.claimed_at < expired)))
        .order_by(HostCommand.created_at).limit(1))
    if not candidate: return Response(status_code=204)
    token=secrets.token_urlsafe(32); token_hash=hashlib.sha256(token.encode()).hexdigest()
    eligible=or_(HostCommand.status=="pending",(HostCommand.status=="claimed") & (HostCommand.claimed_at < expired))
    result=db.execute(update(HostCommand).where(HostCommand.id==candidate.id,eligible).values(
        status="claimed",claim_token_hash=token_hash,claimed_at=now,attempts=HostCommand.attempts+1))
    if result.rowcount != 1: db.rollback(); return Response(status_code=204)
    db.commit(); db.refresh(candidate)
    return {"command_id":candidate.id,"host_id":host_id,"vm_id":candidate.vm_id,"action":candidate.action,
            "payload":json.loads(candidate.payload),"claim_token":token,"attempt":candidate.attempts}

@app.post("/v1/host/commands/{command_id}/ack")
def host_ack_command(command_id:str,data:HostAckIn,host_id:str,authorization:str|None=Header(default=None),db:Session=Depends(get_db)):
    _authorize_host(db,host_id,authorization)
    row=db.scalar(select(HostCommand).where(HostCommand.id==command_id,HostCommand.host_id==host_id))
    if not row or row.status!="claimed" or not row.claim_token_hash: raise HTTPException(404,"Claimed host command not found")
    supplied=hashlib.sha256(data.claim_token.encode()).hexdigest()
    if not hmac.compare_digest(supplied,row.claim_token_hash): raise HTTPException(403,"Invalid command claim token")
    row.status="succeeded" if data.success else "failed"; row.result=json.dumps(data.result); row.error=(data.error or "")[:2000] if not data.success else None; row.completed_at=utcnow(); row.claim_token_hash=None
    db.commit(); return {"accepted":True,"status":row.status}
