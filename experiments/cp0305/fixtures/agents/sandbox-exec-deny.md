---
description: Sandbox probe with execute denied and plugin custom action allowed
mode: primary
steps: 6
permissions:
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
  - action: execute
    resource: "*"
    effect: deny
  - action: msfs_cache_lookup
    resource: "*"
    effect: allow
---
You are synthetic probe. Never modify files. Call the plugin tool guard_cache_lookup with query 'exec-deny-probe' if it is available; report the exact output or the exact error/no-tool result. Do not use shell or edit.
