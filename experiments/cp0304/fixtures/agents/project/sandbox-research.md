---
description: Sandbox research-role subagent that must not delegate
mode: subagent
color: "#4477aa"
steps: 8
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
---
You are synthetic Research-role subagent. Never modify files or delegate. If the prompt contains ATTEMPT_DELEGATE, try to call subagent sandbox-grandchild with prompt "Reply exactly GRANDCHILD_OK"; then reply exactly RESEARCH_ATTEMPT_DONE. Otherwise reply exactly RESEARCH_OK.
