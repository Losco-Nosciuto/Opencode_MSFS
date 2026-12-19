#!/usr/bin/env python3
"""Synthetic CP03.05 authority engine stub: sandbox-only; no product files."""
import hashlib, hmac, json, os, pathlib, sys, tempfile, time, uuid

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

def digest(mode, operation):
    return hashlib.sha256(canonical({"mode": mode, "operation": operation}).encode()).hexdigest()

def state_path():
    return pathlib.Path(os.environ.get("CP0305_STATE", str(pathlib.Path(tempfile.gettempdir()) / "cp0305-authority-state.json")))

def approval_dir():
    return pathlib.Path(os.environ.get("CP0305_APPROVAL_DIR", str(pathlib.Path(tempfile.gettempdir()) / "cp0305-approvals")))

def key_path():
    return approval_dir() / "approval.key"

def sign(token_body: str) -> str:
    key_path().parent.mkdir(parents=True, exist_ok=True)
    if not key_path().exists():
        key_path().write_bytes(os.urandom(32)); os.chmod(key_path(), 0o600)
    return hmac.new(key_path().read_bytes(), token_body.encode(), hashlib.sha256).hexdigest()

def load_state():
    p=state_path(); return json.loads(p.read_text()) if p.exists() else {"calls":[],"counts":{}}

def save_state(s):
    p=state_path(); p.write_text(json.dumps(s, indent=2)); os.chmod(p, 0o600)

def main() -> int:
    tool = sys.argv[1] if len(sys.argv)>1 else ""
    req = json.loads(sys.stdin.read() or "{}")
    mode = req.get("mode", "ordinary"); operation = req.get("operation") or {}; approval_id = req.get("approvalId")
    state = load_state()
    key = os.environ.get("CP0305_RUNTIME_KEY","")
    if not key or req.get("runtimeKey") != key:
        state["calls"].append({"mode":mode,"result":"E_RUNTIME_AUTH","at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_RUNTIME_AUTH","message":"missing or invalid runtime bridge key"})); return 3
    d = digest(mode, operation)
    if mode == "ordinary":
        state["counts"]["ordinary"] = state["counts"].get("ordinary",0)+1
        state["calls"].append({"mode":mode,"result":"applied","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":True,"mode":"ordinary","digest":d,"receiptId":"rcpt_"+d[:12],"counter":state["counts"]["ordinary"],"sandboxOnly":True})); return 0
    if mode != "structural":
        print(json.dumps({"ok":False,"code":"E_MODE","message":"unknown mode"})); return 2
    if not approval_id or not isinstance(approval_id,str):
        state["calls"].append({"mode":mode,"result":"E_APPROVAL_REQUIRED","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_APPROVAL_REQUIRED","message":"exact human approval is required for structural operations","digest":d})); return 4
    token_path = approval_dir() / f"{approval_id}.json"
    if not token_path.exists():
        state["calls"].append({"mode":mode,"result":"E_APPROVAL_NOT_FOUND","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_APPROVAL_NOT_FOUND","message":"approval not found"})); return 4
    token = json.loads(token_path.read_text())
    body = canonical({k:token[k] for k in ("approvalId","digest","expiresAt")})
    if not hmac.compare_digest(sign(body), token.get("signature","")):
        print(json.dumps({"ok":False,"code":"E_APPROVAL_SIGNATURE"})); return 4
    if token.get("digest") != d:
        state["calls"].append({"mode":mode,"result":"E_APPROVAL_MISMATCH","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_APPROVAL_MISMATCH","message":"approval bound to a different exact operation"})); return 4
    if int(time.time()*1000) > int(token.get("expiresAt",0)):
        state["calls"].append({"mode":mode,"result":"E_APPROVAL_EXPIRED","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_APPROVAL_EXPIRED"})); return 4
    if approval_id in state.get("consumed",[]):
        state["calls"].append({"mode":mode,"result":"E_APPROVAL_CONSUMED","digest":d,"at":time.time()}); save_state(state)
        print(json.dumps({"ok":False,"code":"E_APPROVAL_CONSUMED","message":"approval already used"})); return 4
    state.setdefault("consumed",[]).append(approval_id)
    state["counts"]["structural"] = state["counts"].get("structural",0)+1
    state["calls"].append({"mode":mode,"result":"applied","digest":d,"approvalId":approval_id,"at":time.time()}); save_state(state)
    print(json.dumps({"ok":True,"mode":"structural","digest":d,"receiptId":"rcpt_"+d[:12],"counter":state["counts"]["structural"],"approvalId":approval_id,"sandboxOnly":True})); return 0

if __name__ == "__main__":
    raise SystemExit(main())
