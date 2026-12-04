import hashlib, hmac, secrets
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from sqlalchemy import case
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from .config import settings
from .db import get_db
from .models import APIKey, Tenant, RateLimitBucket
ph=PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
bearer=HTTPBearer(auto_error=False)
def hash_password(password:str)->str: return ph.hash(password)
def verify_password(password:str, encoded:str)->bool:
    try: return ph.verify(encoded,password)
    except VerifyMismatchError: return False
def issue_api_key():
    raw="nx_live_"+secrets.token_urlsafe(32)
    digest=hashlib.sha256((settings.api_key_pepper+raw).encode()).hexdigest()
    return raw,digest
def key_digest(raw): return hashlib.sha256((settings.api_key_pepper+raw).encode()).hexdigest()
def current_tenant(creds:HTTPAuthorizationCredentials|None=Depends(bearer), db:Session=Depends(get_db))->Tenant:
    if not creds: raise HTTPException(401,"Bearer API key required")
    row=db.query(APIKey).filter(APIKey.key_hash==key_digest(creds.credentials),APIKey.revoked.is_(False)).first()
    if not row: raise HTTPException(401,"Invalid or revoked API key")
    tenant=db.get(Tenant,row.tenant_id)
    if not tenant or not tenant.active: raise HTTPException(403,"Tenant disabled")
    table=RateLimitBucket.__table__; window=int(__import__("time").time()//60)
    dialect=db.bind.dialect.name
    insert=sqlite_insert if dialect=="sqlite" else postgres_insert if dialect=="postgresql" else None
    if insert is None: raise HTTPException(503,"Database dialect does not support atomic rate limiting")
    statement=insert(table).values(bucket_key="tenant:"+tenant.id,window_start=window,count=1)
    statement=statement.on_conflict_do_update(index_elements=[table.c.bucket_key],set_={
        "window_start":window,
        "count":case((table.c.window_start==window,table.c.count+1),else_=1)
    }).returning(table.c.count)
    count=db.execute(statement).scalar_one(); db.commit()
    if count>settings.api_rate_limit_per_minute: raise HTTPException(429,"Tenant API rate limit exceeded; retry after the current UTC minute")
    return tenant
def require_admin(tenant:Tenant=Depends(current_tenant)):
    if tenant.role!="admin": raise HTTPException(403,"Administrator role required")
    return tenant
def host_auth(value:str|None):
    if not settings.host_agent_secret or not value or not hmac.compare_digest(value,settings.host_agent_secret): raise HTTPException(401,"Host authentication failed")
