from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import select
from .models import RuntimeSession
def utcnow(): return datetime.now(timezone.utc)
def _aware(dt): return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
def seconds_used(db:Session, tenant_id:str, day:str, now:datetime|None=None)->int:
    now=now or utcnow(); total=0
    rows=db.scalars(select(RuntimeSession).where(RuntimeSession.tenant_id==tenant_id)).all()
    target_start=datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    target_end=target_start+timedelta(days=1)
    for r in rows:
        start=_aware(r.started_at); end=_aware(r.ended_at) if r.ended_at else now
        left=max(start,target_start); right=min(end,target_end)
        if right>left: total += int((right-left).total_seconds())
    return total
def remaining_seconds(db:Session,tenant_id:str,limit:int,now:datetime|None=None)->int:
    now=now or utcnow(); return max(0,limit-seconds_used(db,tenant_id,now.date().isoformat(),now))
def open_session(db:Session, vm_id:str, tenant_id:str, now:datetime|None=None):
    now=now or utcnow(); day=now.date().isoformat()
    # Caller must hold the VM row lock in production; unique active session is also checked.
    active=db.scalar(select(RuntimeSession).where(RuntimeSession.vm_id==vm_id,RuntimeSession.ended_at.is_(None)))
    if active: return active
    row=RuntimeSession(vm_id=vm_id,tenant_id=tenant_id,day_utc=day,started_at=now)
    db.add(row); db.flush(); return row
def close_session(db:Session, vm_id:str, now:datetime|None=None):
    now=now or utcnow(); row=db.scalar(select(RuntimeSession).where(RuntimeSession.vm_id==vm_id,RuntimeSession.ended_at.is_(None)).order_by(RuntimeSession.started_at.desc()))
    if not row: return None
    start=_aware(row.started_at); row.ended_at=now; row.accounted_seconds=max(0,int((now-start).total_seconds())); db.flush(); return row
def split_at_midnight(start:datetime,end:datetime):
    """Return UTC day slices; running time is charged to each UTC calendar day."""
    start,end=_aware(start),_aware(end); result=[]; cursor=start
    while cursor<end:
        boundary=datetime.combine(cursor.date()+timedelta(days=1),datetime.min.time(),tzinfo=timezone.utc)
        stop=min(end,boundary); result.append((cursor.date().isoformat(),int((stop-cursor).total_seconds()))); cursor=stop
    return result
