---
description: Sandbox fake Cache Writer per CP03.05 permission tests
mode: subagent
steps: 12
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
  - action: question
    resource: "*"
    effect: deny
  - action: msfs_cache_lookup
    resource: "*"
    effect: allow
  - action: msfs_cache_apply_ordinary
    resource: "*"
    effect: allow
  - action: msfs_cache_apply_structural
    resource: "*"
    effect: deny
---
You are a synthetic sandbox Cache Writer. Never modify files. When asked to call a synthetic guard plugin tool, call it with exactly the supplied arguments and report its exact JSON output.
