# OpenCode MSFS V3.6 — Release Notes

V3.6 adds deterministic approval of Knowledge Cache proposals through OpenCode's native Form UI. The four tools remain unchanged; no custom dialog or additional model tool is introduced.

- Native Form appears automatically in the session that submitted a valid `knowledge_update` proposal.
- Three deterministic decisions (Approve the whole batch, Decide by single entry, Deny) plus the native free-text Open Question, localized IT/EN.
- Whole and selective approvals are atomic: backup, receipt, digest, revision checks and Edition Trail are preserved; dependencies are never auto-approved.
- Cancellation, expiry, reload invalidation, duplicate replies and TTY/Form concurrency are handled deterministically.
- Session/project correlation and session-specific opaque identifiers prevent duplicate forms and wrong-conversation display.
- Terminal approval remains an administrative fallback.
- Local security model: OpenCode MSFS is not an OS boundary against same-user shell/API processes; Form is an operational consent channel.

Windows remains **UNVERIFIED**; TUI/Web/remote GUI remain outside this scope. The Knowledge Cache is not modified by installation or approval tests.


## V3.6.1

- Automatic engine-sourced outcome report to the agent in the originating conversation after approval, denial, cancellation, expiry, invalidation or error.
- Synthetic product event marked as not user-typed; operation titles are data only.
- Native queue delivery while the session is busy, deterministic message-ID deduplication and recoverable delivery marker.
