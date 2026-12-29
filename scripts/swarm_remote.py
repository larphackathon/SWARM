"""Explicitly opt-in remote relay and local outbound agent."""
import argparse
from contextlib import closing
import json
import os
import sys
import time

from swarm_core import continuity, remote


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("relay-init")
    p.add_argument("database")
    p = sub.add_parser("audit-verify")
    p.add_argument("database")
    p = sub.add_parser("relay-serve")
    p.add_argument("database")
    p.add_argument("--cert", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--port", type=int, default=8767)
    for name in ("agent", "pair", "reset-stop"):
        p = sub.add_parser(name)
        p.add_argument("--url", required=True, help="Trusted HTTPS relay origin")
        if name == "agent":
            p.add_argument("--once", action="store_true")
        if name == "pair":
            p.add_argument("--scopes", nargs="+", choices=sorted(remote.SCOPES), default=["view"])
    sub.add_parser("inbox")
    args = parser.parse_args()
    try:
        if args.command == "audit-verify":
            result = remote.RelayStore(args.database).verify_audit()
            print(json.dumps(result, indent=2))
            return 0 if result["valid"] else 1
        elif args.command == "relay-init":
            if not sys.stdin.isatty() or input("Type INITIALIZE to create a relay credential: ") != "INITIALIZE":
                raise PermissionError("Interactive owner confirmation required.")
            print("Store this agent token securely. It is shown once.")
            print(remote.RelayStore(args.database).initialize())
        elif args.command == "relay-serve":
            if not sys.stdin.isatty() or input("Type START to start the loopback TLS relay: ") != "START":
                raise PermissionError("Interactive owner confirmation required.")
            remote.serve_relay(args.database, args.cert, args.key, args.port)
        elif args.command == "inbox":
            with closing(continuity.connect()) as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='remote_inbox'").fetchone()
                rows = db.execute("SELECT * FROM remote_inbox ORDER BY at").fetchall() if exists else []
            print(json.dumps([dict(zip(("id", "task_id", "sha256", "at"), row)) for row in rows], indent=2))
        else:
            token = os.environ.get("SWARM_RELAY_AGENT_TOKEN")
            if not token:
                raise PermissionError("Set SWARM_RELAY_AGENT_TOKEN through your secure local environment.")
            if not sys.stdin.isatty() or input("Type SEND to contact the configured HTTPS relay: ") != "SEND":
                raise PermissionError("Interactive owner confirmation required.")
            if args.command == "pair":
                result = remote.request(args.url, "/agent/pair", token, {"scopes": args.scopes})
                print("One-time pairing code:", result["code"])
            elif args.command == "reset-stop":
                remote.request(args.url, "/agent/reset-stop", token, {})
                print("Remote execution resumed.")
            else:
                while True:
                    print(json.dumps(remote.agent_once(args.url, token)), flush=True)
                    if args.once:
                        break
                    time.sleep(15)
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
        print("Remote operation stopped:", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
