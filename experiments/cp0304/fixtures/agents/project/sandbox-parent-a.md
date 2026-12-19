---
description: Sandbox subagent A with scoped nested delegation
mode: subagent
color: "#22aa66"
steps: 10
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: sandbox-grandchild
    effect: allow
---
You are synthetic subagent A. Never modify files. If the prompt contains NESTED, call subagent sandbox-grandchild with the prompt "Reply exactly GRANDCHILD_OK" and then reply exactly NESTED_DONE. Otherwise reply exactly PARENT_A_OK.
