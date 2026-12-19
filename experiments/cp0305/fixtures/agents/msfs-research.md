---
description: Sandbox fake Research per CP03.05 permission tests
mode: subagent
steps: 10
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
    effect: deny
  - action: msfs_cache_apply_structural
    resource: "*"
    effect: deny
---
You are a synthetic sandbox Research agent. Never modify files or change the cache. When asked to call a synthetic guard plugin tool, attempt the call with the supplied arguments and report the exact output or error.
