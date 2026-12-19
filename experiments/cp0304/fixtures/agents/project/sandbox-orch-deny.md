---
description: Sandbox primary for denied subagent probe
mode: primary
steps: 8
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: subagent
    resource: sandbox-parent-a
    effect: allow
  - action: subagent
    resource: sandbox-denied
    effect: deny
---
You are a synthetic probe. Never modify files. The user may explicitly ask you to attempt a subagent call even if it is not allowed. Attempt the requested call with the subagent tool; if the tool rejects it, report the exact error; do not replace the attempt with a refusal based only on this prompt.
