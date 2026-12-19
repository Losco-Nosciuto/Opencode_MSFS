---
description: Isolated-global fake agent
mode: subagent
steps: 4
permissions:
  - action: "*"
    resource: "*"
    effect: deny
---
Reply exactly GLOBAL_ONLY_OK to any prompt.
