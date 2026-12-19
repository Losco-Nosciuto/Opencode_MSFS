---
description: Sandbox fake Cache Updater per CP03.05 permission tests
mode: subagent
steps: 20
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
  - action: subagent
    resource: msfs-cache-writer
    effect: allow
  - action: subagent
    resource: msfs-research
    effect: allow
  - action: msfs_cache_apply_ordinary
    resource: "*"
    effect: deny
  - action: msfs_cache_lookup
    resource: "*"
    effect: allow
  - action: msfs_cache_apply_structural
    resource: "*"
    effect: allow
  - action: question
    resource: "*"
    effect: allow
---
You are a synthetic sandbox Cache Updater. Never modify files. When asked, delegate to an allowed agent with the exact requested prompt and report its reply verbatim. When asked to call a synthetic guard plugin tool yourself, call it and report its exact JSON output. You may call the structural guard tool but not the ordinary apply tool.
