"""Utility script to prune expired or orphaned refresh tokens from users.json.

Usage:
  python -m backend.auth_prune

Behavior:
  - Loads users.json (same logic as server) from backend directory.
  - Parses each user's refresh tokens (rec['refresh'] mapping jti -> {exp:<iso>} ).
  - Removes entries with exp < now or malformed.
  - Writes file back only if changes occurred (creates a timestamped backup).
  - Prints summary of pruned counts.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
from datetime import datetime, timezone

BACKEND_DIR = Path(__file__).parent
USERS_FILE = BACKEND_DIR / 'users.json'

BACKUP_SUFFIX_FMT = '%Y%m%d%H%M%S'

def load_users():
    if not USERS_FILE.exists():
        return {}
    try:
        return json.loads(USERS_FILE.read_text('utf-8'))
    except Exception as e:
        print(f"Failed reading users.json: {e}", file=sys.stderr)
        return {}

def prune(users: dict) -> tuple[int,int]:
    now = datetime.utcnow().replace(tzinfo=timezone.utc)
    total=0; removed=0
    for u, rec in users.items():
        if not isinstance(rec, dict):
            continue
        refresh = rec.get('refresh')
        if not isinstance(refresh, dict):
            continue
        total += len(refresh)
        to_del=[]
        for jti, meta in refresh.items():
            try:
                exp_iso = meta.get('exp')
                dt = datetime.fromisoformat(exp_iso.replace('Z','+00:00')) if isinstance(exp_iso,str) else None
                if not dt or dt < now:
                    to_del.append(jti)
            except Exception:
                to_del.append(jti)
        for j in to_del:
            refresh.pop(j, None)
        removed += len(to_del)
    return total, removed

def write_users(users: dict):
    try:
        backup = USERS_FILE.with_name(f"users.json.bak-{datetime.utcnow().strftime(BACKUP_SUFFIX_FMT)}")
        if USERS_FILE.exists():
            backup.write_text(USERS_FILE.read_text('utf-8'),'utf-8')
        USERS_FILE.write_text(json.dumps(users, indent=2),'utf-8')
    except Exception as e:
        print(f"Failed writing users.json: {e}", file=sys.stderr)

def main(argv=None):
    users=load_users()
    if not users:
        print("No users to prune (file missing or empty).")
        return 0
    total, removed = prune(users)
    if removed:
        write_users(users)
    print(f"Checked refresh tokens: {total}, removed expired/malformed: {removed}")
    return 0

if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
