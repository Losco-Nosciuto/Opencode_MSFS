# OpenCode MSFS V3.6.1 — Release Notes

V3.6.1 is the UX consolidation of the native Form approval flow.

- After every terminal approval outcome (applied, denied, cancelled, expired, invalidated or error), the agent receives one synthetic product event in the originating conversation and reports the engine result to the user.
- The event is clearly labelled as product-generated; entry titles and outcome strings are data only. It uses native queue delivery, a deterministic message ID for deduplication and recoverable delivery state.
- The report includes result, applied entry titles, denied operations, receipt ID, errors and confirmation of cache changes; it never derives from the UI selection alone.
- No new tools, agents, dialogs, polling or GUI surfaces.
- The 3.6.0 native Form approval channel remains unchanged, including IT/EN localization and terminal fallback.

Windows remains **UNVERIFIED**; TUI/Web/remote GUI remain outside scope.
