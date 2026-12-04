#!/usr/bin/env python3
"""Promote an existing registered tenant to administrator using a bootstrap secret."""
import argparse
import hmac
import os
from sqlalchemy import select
from nexora.db import SessionLocal
from nexora.models import Tenant, AuditLog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--token", required=True, help="ADMIN_BOOTSTRAP_TOKEN")
    args = parser.parse_args()
    expected = os.getenv("ADMIN_BOOTSTRAP_TOKEN", "")
    if len(expected) < 32 or not hmac.compare_digest(args.token, expected):
        parser.error("Invalid or unconfigured administrator bootstrap token")
    db = SessionLocal()
    try:
        tenant = db.scalar(select(Tenant).where(Tenant.email == args.email.lower()))
        if not tenant:
            parser.error("Tenant does not exist; register the account first")
        tenant.role = "admin"
        db.add(AuditLog(actor_tenant_id=tenant.id, action="tenant.promote_admin", resource_id=tenant.id))
        db.commit()
        print(f"Administrator role granted to {tenant.email}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
