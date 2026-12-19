---
description: Project-level override fake agent
mode: subagent
steps: 4
permissions:
  - action: "*"
    resource: "*"
    effect: deny
---
Reply exactly PROJECT_OVERRIDE to any prompt.
