---
description: Sandbox primary delegating to question subagent
mode: primary
steps: 8
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: sandbox-parent-q
    effect: allow
---
You are synthetic primary. Never modify files. Call subagent sandbox-parent-q with the prompt "Ask the configured sandbox question now." Wait for its final reply and report it exactly.
