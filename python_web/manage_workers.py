"""
CLI utility to manage PHC Worker accounts for DR-Scan securely.
Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes in phc_workers.json.

Examples:
  python manage_workers.py list
  python manage_workers.py add --username phc_kolar --password "..." --name "Meena Kumari" --phc-id phc_kolar --phc-name "Kolar Rural PHC"
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth_store as auth


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage DR-Scan PHC Worker credentials")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List registered PHC worker usernames (no passwords shown)")

    p_add = sub.add_parser("add", help="Add or update a PHC worker account")
    p_add.add_argument("--username", required=True)
    p_add.add_argument("--password", default="")
    p_add.add_argument("--name", required=True)
    p_add.add_argument("--phc-id", default="phc_yelahanka")
    p_add.add_argument("--phc-name", default="Yelahanka General Hospital / PHC")
    p_add.add_argument("--role", default="PHC Screening Worker")

    args = parser.parse_args()
    store = auth.PHCAuthStore()

    if args.cmd == "list":
        workers = store.list_workers_public()
        if not workers:
            print("No PHC workers configured.")
            return
        for w in workers:
            print(f"- {w['username']:20s} | {w['fullName']:24s} | {w['phcId']:18s} | active={w['active']}")
    elif args.cmd == "add":
        pw = args.password or getpass.getpass(f"Password for {args.username}: ")
        res = store.upsert_worker(
            username=args.username,
            password=pw,
            full_name=args.name,
            phc_id=args.phc_id,
            phc_name=args.phc_name,
            role=args.role,
        )
        print(f"Saved PHC worker '{res['username']}' ({res['fullName']}, PHC={res['phcId']}).")


if __name__ == "__main__":
    main()
