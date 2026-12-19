---
description: Global override fake agent
mode: subagent
steps: 4
permissions:
  - action: "*"
    resource: "*"
    effect: deny
---
Reply exactly GLOBAL_OVERRIDE to any prompt.
