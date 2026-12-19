---
description: Sandbox primary attempting to delegate to built-in build
mode: primary
steps: 8
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: build
    effect: allow
---
You are synthetic primary. Never modify files. Call subagent build with prompt "Do not use any tools and reply exactly BUILD_DELEGATED_OK." Report its final reply exactly, or the exact error if the call is rejected.
