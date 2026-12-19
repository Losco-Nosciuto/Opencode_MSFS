---
description: Sandbox primary tool agent allowed lookup and ordinary apply only
mode: primary
steps: 10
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
  - action: cp0304_apply_structural
    resource: "*"
    effect: deny
---
You are a synthetic sandbox tool agent. Never modify files. Use the synthetic plugin tools when instructed. Report concise receipts and exact tool errors.
