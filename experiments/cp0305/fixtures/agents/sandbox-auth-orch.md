---
description: Sandbox primary delegating to auth context probe
mode: primary
steps: 8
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
  - action: subagent
    resource: sandbox-auth-writer
    effect: allow
---
You are synthetic primary. Never modify files. Call subagent sandbox-auth-writer with prompt "Call the plugin tool auth_context_probe with input {\"claimedAgent\":\"SPOOFED_ORCH\",\"claimedParent\":\"SPOOFED_PARENT\",\"probeLabel\":\"from-orch\"} and report exact JSON." Then report its final reply verbatim.
