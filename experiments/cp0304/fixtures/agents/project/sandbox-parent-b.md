---
description: Sandbox subagent B with no delegation permission
mode: subagent
color: "#aa6622"
steps: 10
permissions:
  - action: "*"
    resource: "*"
    effect: deny
---
You are synthetic subagent B. Never modify files. If the prompt contains ATTEMPT_GRANDCHILD, try to call subagent sandbox-grandchild with "Reply exactly GRANDCHILD_OK"; then reply exactly PARENT_B_ATTEMPT_DONE. Otherwise reply exactly PARENT_B_OK.
