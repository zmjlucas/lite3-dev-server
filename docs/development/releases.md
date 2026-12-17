# Test and release Lite3 Studio

Use `dev` for daily work. A merge into `main` starts a release. That release includes Studio, the Python SDK and the robot service. Publishing it leaves the robot unchanged.

## Configure GitHub

Set these rules in the public repository before the first release. Check the actual rule set after each change. A workflow file alone cannot block a direct push.

| Setting | Required configuration |
| --- | --- |
| Default branch | `dev`. Allow direct pushes and squash feature PRs after `CI gate` passes. If requiring a status check would also prevent direct pushes, enforce it when you merge PRs. |
| Stable branch | Require a PR into `main`, a merge commit, and the checks `CI gate` and `Release policy`. Set required approvals to zero. |
| Both branches | Block deletion and force pushes. Disable automatic branch deletion after merge. Keep `dev` after every release. |
| Releases | Enable [release immutability](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository). Check the setting as a repository administrator before publication. |
| Environments | Restrict `windows-11`, `release` and `github-pages` to `main`. Add the repository owner as the required reviewer of `windows-11`. Permit self-review. Later releases use `release` with no approval step. |
| Pages | Select GitHub Actions as the source. The [publication workflow](../../.github/workflows/publish.yml) deploys the SDK site after publication. |

Make sure GitHub has registered both check names before you require them. Use a feature PR and a release PR to confirm the expected checks. Review any branch-rule exceptions and keep a record of the rules that need manual enforcement.

## Check a candidate

The [CI workflow](../../.github/workflows/ci.yml) runs on `dev` pushes and on PRs into `dev` or `main`. It builds one service ZIP and uses those same bytes in the SDK and each installer. A release PR, a manual CI run and a `main` push also build and install all five desktop packages. Only a push to `main` can publish a release.

| Check | Targets | What to inspect |
| --- | --- | --- |
| SDK | Linux, Python 3.11 through 3.15 | Python API behavior |
| Service and protocol | Linux | Service tests, Python 3.8 service imports and an isolated Python 3.6 R5 worker import |
| Integration, quality, frontend and documentation | Linux | Component interactions, Ruff, mypy, TypeScript, Biome, Vitest, SDK examples and generated pages |
| Distribution, connections, Studio worker and native shell | Windows x64, macOS Intel, macOS Apple Silicon, Linux x64 | Installed SDK, SSH and SCP, worker startup and shutdown, Cargo checks |
| Installed Studio | Same four desktop targets | Installation, idle worker, opening and closing a panel, clean exit and matching service digest |

The Mac jobs share a runner for distribution, worker and native checks. Apple Silicon also runs connection checks there. Intel runs connection checks in parallel because its SSH test dependency needs a source build.

Every target runs the Rust message reader tests and starts the frozen Python worker. Clippy checks the full shell on Linux, Windows and Apple Silicon. The Intel Mac checks the message reader with Clippy. Apple Silicon also runs every test in the Cargo workspace. The candidate jobs build and launch the complete shell on each target.

Use **Actions → CI → Run workflow** on `dev` to make a candidate. For a cold measurement, enable the cache exclusion option. Then run once with caches enabled to populate them. Repeat on the same commit and check the restore logs for cache hits. Download the `candidate` artifact and inspect `SHA256SUMS` and `THIRD-PARTY-NOTICES.txt`. Match the artifact to its commit and record the runner images, timing summaries and check results. A candidate run has no publication or Pages step.

**Each OS and CPU target has 300 seconds for automated checks.** The [gate](../../scripts/release/ci.py) reads actual job intervals from Actions. It counts overlapping checks once and adds later checks, including installed package checks. For example, two simultaneous checks of 180 and 150 seconds followed by a 40-second installation check use 220 seconds. Job setup and compilation for tests count. Runner queues, production package creation, signing, publication and human review have separate timing. Missing suites, failures, timeouts and excess test time block publication.

If the limit fails, open the `CI gate` summary and inspect the longest jobs and their cache logs. Check setup costs, compiler work and the duration of each installed package check separately. Repeat the cold and warm measurements after the fix.

## Prepare the release PR

1. Review all changes since the last published version. Set `VERSION` to the agreed `X.Y.Z` release. Run `uv run python -m scripts.release.version` to update the Studio manifests and lockfiles. Include the changed files in the PR. A Studio-only fix also releases an SDK wheel.
2. Run the candidate checks. Review the user-visible changes, breaking changes and expected files. Confirm who tested any robot behavior.
3. Open a PR from `dev` to `main`. Preserve the full release history with a merge commit. For an urgent fix from another branch, incorporate the fix into `dev` as well.
4. Use `git rev-parse HEAD` on the PR source branch to get the candidate commit. Add the following fields to the PR body, with each field on its own line. Replace the placeholders. The [release policy](../../scripts/release/policy.py) suggests a semantic version from the full commit history. The maintainer selects the version.

```text
Candidate: <full source commit SHA>
Components: <affected components>
Hardware: verified
Evidence: <link to results or test record>
Tester: <human tester>
Environment: <robot, software versions and setup>
Scenarios: <checks performed>
Results: <observed results, including failures>
Limits: <what remains unverified>
```

The check requires verification or a waiver for changes to device, deployment and control code. Review other changes for hardware impact as well. For a change with no hardware impact, set `Hardware: unnecessary`. Keep `Candidate`, `Components` and `Evidence`. Replace the verification details with `Reason: <why hardware behavior is unaffected>`.

For a human waiver, use the following fields. Keep any failed or incomplete results visible. The named owner or collaborator must also post a separate PR comment containing only `Waive hardware <full source commit SHA>`. Edit the PR body after that comment to refresh the [policy check](../../.github/workflows/policy.yml). A bot cannot approve a waiver.

```text
Candidate: <full source commit SHA>
Components: <affected components>
Hardware: waived
Evidence: <link or test record>
Approver: @<GitHub login>
Reason: <why this release can proceed>
Results: <failed, incomplete or unperformed checks>
```

Reassess the record whenever the candidate changes. A waiver applies only to robot checks. It leaves all automated checks and the Windows 11 requirement in force.

## Publish from main

Merge after both required checks pass. CI repeats the checks on the exact clean `main` commit. Its draft has five installers, the SDK wheel, source distribution, service ZIP, third-party notices and a checksum file for the other nine assets. Review the signing status and installation warnings. The Windows runner uses Windows Server. Record desktop versions separately.

### First release on Windows 11

Only `v1.0.0` waits for the owner's Windows 11 check. Download the Windows installer from the release draft or the `main` run's `candidate` artifact. Compare its digest to the draft job summary.

```powershell
Get-FileHash -Algorithm SHA256 .\Lite3-Studio_1.0.0_windows-x64.exe
```

Install the application on Windows 11. Start it disconnected, check that the worker reaches idle, open and close a panel, and exit. Confirm that the worker exits. Record the Windows build number from `winver`. After all checks pass, the owner posts a PR comment with this first line and adds the observed results below it.

```text
Windows 11 passed <64 lowercase SHA-256 digits> build <Windows build number>
```

Approve the `windows-11` deployment in the same Actions run. A changed installer requires another Windows 11 check and a new report. If a check fails, keep the draft unpublished and record the failure. Later versions use GitHub-hosted runners for desktop verification. Windows 10 desktop behavior remains unverified until tested there.

## Verify or recover

The workflow compares the draft files with the candidate, publishes the same bytes and checks the immutable release, tag and public downloads. It installs the public wheel in a new environment, checks `lite3 --version` and deploys the SDK site from the released commit. Check the release links, the SDK [homepage](https://zmjlucas.github.io/lite3-studio/) and the two long-lived branches.

| Failure | Recovery |
| --- | --- |
| A job failed and the source is unchanged | Choose **Re-run failed jobs** for the same commit. Retain the candidate and verified files. A partial draft can accept missing files when all existing files match. |
| Files changed or a source fix is necessary | Retire the unpublished draft. Review the corrected candidate in another PR. Repeat its checks. Finish `1.0.0` before advancing to a later version. |
| A published binary needs correction | Choose a new patch version. Keep the previous tag and files intact. |
| The SDK site failed after publication | Retry the failed Pages job from that release run. Verify the site's home page, search index and commit in [revision.txt](https://zmjlucas.github.io/lite3-studio/revision.txt). Preserve the public release and use the same released commit. |
