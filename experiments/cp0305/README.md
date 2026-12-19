# CP03.05 — Permission and Approval Sandbox Fixtures (not product code)

Additional synthetic fixtures used by `docs/PERMISSION_DESIGN.md`. They reuse `experiments/cp0304/` and are not imported by OpenCode, agents or utilities.

After setting up a CP03.04 sandbox (`CP0304_SB=/tmp/opencode/cp0305`):

1. Copy `fixtures/plugin/cp0305-guard` and `fixtures/plugin/cp0305-probe` into `$CP0304_SB/project/.opencode/plugins/`.
2. Copy `fixtures/agents/*.md` into `$CP0304_SB/project/.opencode/agents/`.
3. Copy `fixtures/authority_engine.py` and `fixtures/approval_helper.py` to `$CP0304_SB/`.
4. Create a synthetic implementation project from `fixtures/implproj/` in `$CP0304_SB/implproj/`, then copy `fixtures/agents/msfs-orchestrator.md` into its `.opencode/agents/` and `fixtures/plugin/cp0305-guard/` into its `.opencode/plugins/`.
5. Export runtime-only values before running `opencode-cli --standalone run`: `CP0305_AUTHORITY_ENGINE`, `CP0305_RUNTIME_KEY` (synthetic test value), `CP0305_STATE`, `CP0305_APPROVAL_DIR`, `CP0305_GUARD_LOG`, `CP0305_PROBE_LOG`.

**Approval simulation only:** `approval_helper.py` is a synthetic demonstration of an out-of-band human confirmation boundary. It is not a production authenticator. Never connect it to real cache files. Delete the `/tmp` sandbox after use; no credentials or real cache are included in these fixtures.

Expected evidence in `docs/PERMISSION_DESIGN.md`: runtime context via `ctx.session.get`; direct-caller guard; approved/denied structural operations; `--auto` cannot bypass missing approval; `general` scoped implementation test with plugin guard denying cache apply.
