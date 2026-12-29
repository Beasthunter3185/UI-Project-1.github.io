# Fixing a bug: a test shows it first

A part of a plan for a repo can be marked **Fixes a bug: a new test must show it first** (Build, in the part). It is then done in two steps on the same PC, each with its own reviewer.

1. **The test.** The developer model writes only a new test. The PC runs that one file alone, three times, on the code as it is. It must fail every time, in the same place, by a check of its own.
   A tester model then reads the report, the test and the failure, and answers one question: **is this the bug that was reported?** If not, the test is written again.
   If the test ended in an error instead of a failed check, the PC says so there: a mistake in the test's setup looks the same.
2. **The fix.** It starts from the commit with that test and may not change it. The same test must now pass, three times of three, and so must all other checks. Then the reviewers you ticked read the fix.

A run cannot finish without both results. The approval card says all this, and which model answers the question. Only the fix is offered for publishing; the test is in it.

**Write in the goal** what is wrong, how to see it, and what should happen instead. The models judge the test by those words.

## What it needs
- A repo, and a check that runs tests: `pytest`, or a project's own check.
- **For a project with its own checks:** the command that runs one test file, in Agent Worker, step 10, field **One test file**, with `{file}` where the path goes. **Suggest commands** fills it
  in for mocha, jest, vitest, node and pytest. For cargo and go, which run packages, there is no suggestion. Without it, a plan with such a part is refused with that reason.
- The worker of this version on the PC. An older one is not given any task of such a run.

## Tests that failed before, and tests that fail now and then
- What fails on the start commit is written down before anything changes. In the fix, and when parts are put together, a check that fails **only in those tests** does not count against the work. The page, the
  report and a pull request say "failed only in tests that failed before this work". If one other test fails, or the output does not name every test that failed, the check counts as failed.
- If all tests together fail, they are run again. Two good runs of three count as passed, and the result starts with **Unsteady** and names the test. The same goes for the start commit: only what fails twice counts as failing before.
- The new test itself gets no such allowance. If it fails only sometimes, it proves nothing and is sent back.
- Parts that are **not** marked are judged as before: every required check must pass.

## If it stops
- **"No test was found that shows this bug every time":** the goal was too vague, or the bug does not happen in a test. Copy the plan and describe the bug more exactly.
- **The test is wrong but passed its review:** the fix can then never pass, because it may not touch the test. Remove the run and start again with a clearer goal.

## For developers
- `coordinator/bug_proof.py` makes the two tasks (`tasks.bug_step`, schema v30), refuses plans that could not work, and says what a step must report: `bug-shown` or `bug-fixed`, next to the policy's checks.
  `gates.passed` asks for them. `gate_results.known` is set by the coordinator from `baselines`, never on the worker's word.
- `worker_node/bug_test.py` runs the file; `worker_node/test_output.py` reads the names of failed tests and answers "nobody can tell" unless it finds as many as the run says failed.
- The first task may add test files only (`loop_schema.is_test`), checked on the PC and again by the coordinator. Its files are added to what the combination may contain (`bug_proof.shown`).
