# Contribute an SDK change

Start from [the development setup](development.md). Check [existing issues](https://github.com/zmjlucas/lite3-studio/issues) for the behavior you want to change. Describe the task, the current result and an observable acceptance condition. Use the [private reporting process](https://github.com/zmjlucas/lite3-studio/blob/dev/SECURITY.md) for sensitive issues.

## Change the public API

1. Write a focused test for the user-visible behavior. For a hardware request, use the smallest appropriate boundary in the test suite. Keep actual hardware verification separate.
2. Update the implementation and its typed exports in `lite3.sdk`. Use full joint names, `Deg` or `Rad` for angular values, and typed records for structured results.
3. Check each caller. For a command, include validation, the sequence builder, both Python export modes and recorded step review. Preserve operation IDs and verification evidence on failure.
4. Add a consumer case to `tests/fixtures/sdk_typecheck.py` when the public type contract changes. For a literal limit, extend the corresponding range fixture and run `uv run check types`.
5. Update the relevant task page and its runnable example. Run the [focused checks](development.md#run-focused-checks) and the [installed package check](development.md#check-an-installed-package).

## Write and preview an example

Keep each runnable program in `docs/sdk/examples/`. Import from `lite3.sdk`, annotate functions, and put `asyncio.run(main())` behind the script guard. Begin with a read-only observation. Explain any physical action before the program and describe what the reader should see.

In Markdown, put `--8<-- "docs/sdk/examples/status.py"` inside a Python code fence to include the status program.

Run `uv run zensical serve` from the repository root. Open the local URL it prints. Check the rendered example, nearby warning and links. Run `uv run check docs` before review. Keep this site focused on SDK use and development.

## Open a pull request

Target `dev`. Use a Conventional Commit subject and keep each change focused. Link the issue and include the actual test commands, results, Python versions and platforms checked. Explain any breaking API change with a short migration example.

!!! warning "Report hardware evidence separately"
    Ask the operator for approval before real movement. Describe the direction, speed and duration. Record what the operator observed, including failures. A passing client test cannot establish physical behavior. Only a human can authorize a hardware waiver.

See the [repository contribution guide](https://github.com/zmjlucas/lite3-studio/blob/dev/CONTRIBUTING.md) for project-wide review and release requirements.
