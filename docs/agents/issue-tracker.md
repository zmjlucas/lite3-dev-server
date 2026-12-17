# Issue tracker: GitHub

Track work in GitHub Issues. Store accepted architecture decisions in [docs/adr](../adr/). Keep local planning files private. Use the `gh` CLI. In this checkout, `origin` identifies `zmjlucas/lite3-studio`.

## Issue operations

- Create an issue: `gh issue create --title "..." --body-file <file>`.
- Read an issue and its comments: `gh issue view <number> --comments`. Use `--json number,title,body,labels,comments` when structured output is useful.
- List issues: `gh issue list --state open`. Use `--label`, `--state`, `--limit`, and `--json` to select the results you need.
- Add a comment: `gh issue comment <number> --body-file <file>`.
- Add or remove a label: `gh issue edit <number> --add-label "..."` or `--remove-label "..."`.
- Close an issue: `gh issue close <number> --comment "..."`.

When a skill says to publish to the issue tracker, create a GitHub issue. When it says to fetch a ticket, read the issue and its comments.

## Pull requests as a triage surface

**PRs as a request surface: no.** Set this flag to `yes` if external pull requests are treated as feature requests. When enabled, use `gh pr` to read, list, comment on, label, and close pull requests.

GitHub issues and pull requests share a number sequence. If the type of a number is unknown, try `gh pr view <number>` and then `gh issue view <number>`.

## Wayfinding operations

- Create the map as an issue with the `wayfinder:map` label.
- Create each ticket as an issue with a `wayfinder:<type>` label. The types are `research`, `prototype`, `grilling`, and `task`.
- Link each child to the map with GitHub sub-issues. Get the child's numeric database ID with `gh api "repos/{owner}/{repo}/issues/<child>" --jq .id`. Add it with `gh api --method POST "repos/{owner}/{repo}/issues/<map>/sub_issues" -F "sub_issue_id=<child-database-id>"`. If sub-issues are unavailable, add the child to a task list in the map and add `Part of #<map>` to the child.
- Use GitHub issue dependencies for blocking. Get the blocker's numeric database ID in the same way, then run `gh api --method POST "repos/{owner}/{repo}/issues/<child>/dependencies/blocked_by" -F "issue_id=<blocker-database-id>"`. If dependencies are unavailable, add `Blocked by: #<number>` to the child.
- To find the frontier, list the map's open children in map order. Exclude assigned children and children with an open blocker. For native dependencies, list blockers with `gh api --paginate "repos/{owner}/{repo}/issues/<child>/dependencies/blocked_by"` and check their states.
- Claim a ticket with `gh issue edit <number> --add-assignee @me` before work starts.
- Resolve a ticket by posting the answer, closing the issue, and adding a short linked decision to the map.
