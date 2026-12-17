## Change

Describe the problem, affected components and observable result. Link the issue and explain any breaking API change.

## Automated checks

List the commands, platforms, results and untested targets. Link the Actions run. Include the SDK guide review for public API changes.

## Hardware evidence

Describe what was tested on the robot, who observed it, and any failures or missing checks. Keep raw logs and identifying information private.

## Release to main

Delete this section for feature PRs. For releases, confirm `VERSION` and complete the declaration below using [the release procedure](../docs/development/releases.md). Keep one value per line. Retain the fields for your outcome. A waiver requires a separate human comment on this PR.

```text
Candidate: <FULL_HEAD_SHA>
Components: <AFFECTED_COMPONENTS>
Hardware: <verified | waived | unnecessary>
Evidence: <LINK_OR_SUMMARY>
Tester: <@name>
Environment: <ROBOT_AND_SYSTEM>
Scenarios: <ACTIONS>
Results: <OBSERVATIONS_AND_FAILURES>
Limits: <UNTESTED_CASES>
Approver: <@name>
Reason: <REASON>
```
