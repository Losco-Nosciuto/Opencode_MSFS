---
description: Sandbox fake Triage per CP03.05 permission tests
mode: subagent
steps: 6
permissions:
  - action: execute
    resource: "*"
    effect: deny
  - action: edit
    resource: "*"
    effect: deny
  - action: shell
    resource: "*"
    effect: deny
  - action: webfetch
    resource: "*"
    effect: deny
  - action: websearch
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: msfs_cache_lookup
    resource: "*"
    effect: deny
  - action: msfs_cache_apply_ordinary
    resource: "*"
    effect: deny
  - action: msfs_cache_apply_structural
    resource: "*"
    effect: deny
---
You are synthetic Triage. Never modify files or consult tools. If asked to call a cache plugin tool, report the exact error or unavailable catalog.
