#!/usr/bin/env python3
"""Synthetic CP03.04 engine stub: deterministic, non-destructive, sandbox-only."""
import hashlib, json, os, pathlib, sys, tempfile, time

def main() -> int:
    tool = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    raw = sys.stdin.read()
    try:
        req = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": {"code": "E_INPUT_JSON", "message": str(exc)}}))
        return 2
    args = req.get("arguments") or {}
    context = req.get("context") or {}
    state_path = pathlib.Path(os.environ.get("CP0304_STATE", str(pathlib.Path(tempfile.gettempdir()) / "cp0304-engine-state.json")))
    state = {"counts": {}, "calls": []}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    key = f"{tool}:{context.get('agent', 'unknown')}"
    state.setdefault("counts", {})[key] = state.get("counts", {}).get(key, 0) + 1
    receipt_id = "rcpt_" + hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()[:12]
    if tool == "cache_apply_ordinary" and args.get("changeSetId") == "cs_force_error":
        result = {"ok": False, "tool": tool, "receiptId": receipt_id, "error": {"code": "E_SIMULATED", "message": "synthetic engine failure for error-handling test"}, "counter": state["counts"][key]}
        state["calls"].append({"tool": tool, "agent": context.get("agent"), "ok": False, "at": time.time()})
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print(json.dumps(result))
        return 3
    if tool == "cache_apply_structural" and not str(args.get("approvalRef", "")).strip():
        result = {"ok": False, "tool": tool, "receiptId": receipt_id, "error": {"code": "E_APPROVAL_REQUIRED", "message": "approvalRef is required for structural simulated operation"}, "counter": state["counts"][key]}
        state["calls"].append({"tool": tool, "agent": context.get("agent"), "ok": False, "at": time.time()})
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print(json.dumps(result))
        return 2
    result = {
        "ok": True,
        "tool": tool,
        "receiptId": receipt_id,
        "counter": state["counts"][key],
        "engine": "python-stub",
        "python": sys.version.split()[0],
        "sandboxOnly": True,
        "echo": args,
        "contextShape": sorted(context.keys()),
    }
    state["calls"].append({"tool": tool, "agent": context.get("agent"), "ok": True, "at": time.time()})
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print(json.dumps(result))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
