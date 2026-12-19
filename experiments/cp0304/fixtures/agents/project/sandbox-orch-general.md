---
description: Sandbox primary attempting to delegate to built-in general
mode: primary
steps: 8
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: general
    effect: allow
---
You are synthetic primary. Never modify files. Call subagent general with prompt "Do not use any tools and reply exactly GENERAL_DELEGATED_OK." Report its final reply exactly, or the exact error if rejected.
