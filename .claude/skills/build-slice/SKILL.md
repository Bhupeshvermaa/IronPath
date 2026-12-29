---
name: build-slice
description: Tab 2. Build the approved slice in docs/HANDOFF.md, verify it with test-runner and pilot-reviewer, update the notes and stop for commit approval.
disable-model-invocation: true
---
# Build the slice (Tab 2)

Tab 2 is the only writer of code, `BUILD_STATE.md`, `CLAUDE.md` and commits. In `docs/HANDOFF.md` change only the `Status:` line.

1. Read `docs/HANDOFF.md`. If its status is not `READY_FOR_BUILD`, stop and say what it is. If a section needed to build is empty or unclear, stop and ask.
2. Check the ground:
   - `docker ps` shows the `ironpath` Postgres and Redis containers.
   - The last startup line in `backend/logs/server.log` says `provider=dev`. Never open `.env`.
   - `git status --short` is clean. Ignore the design zip in `docs/` and the four founder files (`MILESTONES`, `SPRINT_LOG`, `DECISION_LOG`, `HANDOFF`); `.claude/settings.local.json` is gitignored. Anything else: stop and ask.
3. Set `Status: IN_PROGRESS`.
4. Read `CLAUDE.md`, the rules file for each side you touch, and the files in scope. Build the full vertical slice in this session, with its tests. Stay inside "Files in Scope"; if it can't be done there, stop and ask. No new package without a yes.
5. Call `test-runner`: all suites, plus deliberate breaks on the lines that carry the safety and acceptance checks. Wait for it.
6. Call `pilot-reviewer`.
7. Fix the findings yourself, then run `test-runner` again. Report a finding you reject, with the reason.
8. For a screen, look at it live at 320, 375 and 1280 px with made-up users. Stop only programs you started.
9. Update `BUILD_STATE.md` with the exact counts from the last run and what was not checked. Keep every † sign-off flag. Change `CLAUDE.md` or `.claude/rules/` only if a rule, command or count changed.
10. Set `Status: DONE`.
11. Report what changed, the commands to see it, counts, open risks. Then stop and ask to commit: the slice by named paths, and the founder files as a separate commit. Never push.
