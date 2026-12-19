#!/usr/bin/env python3
"""Test-only simulated human approval helper. In production this boundary must be a real TTY/desktop/keyring human confirmation outside agent tools."""
import argparse, json, pathlib, sys, time, uuid
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import authority_engine as eng

p=argparse.ArgumentParser()
p.add_argument("--operation", required=True, help="exact JSON operation payload")
p.add_argument("--seconds", type=int, default=300)
a=p.parse_args()
op=json.loads(a.operation)
d=eng.digest("structural",op)
phrase=f"APPROVE {d[:12]}"
print("Synthetic structural operation; exact digest:", d, "operation:", json.dumps(op, sort_keys=True))
try:
    answer=input(f"Human confirmation required: type {phrase}: ").strip()
except EOFError:
    answer=""
if answer != phrase:
    print("cancelled"); raise SystemExit(5)
aid="apr_"+uuid.uuid4().hex[:16]
expires=int(time.time()*1000)+a.seconds*1000
body=eng.canonical({"approvalId":aid,"digest":d,"expiresAt":expires})
token={"approvalId":aid,"digest":d,"expiresAt":expires,"signature":eng.sign(body)}
eng.approval_dir().mkdir(parents=True, exist_ok=True)
f=eng.approval_dir()/f"{aid}.json"; f.write_text(json.dumps(token)); pathlib.Path(f).chmod(0o600)
print(aid)
