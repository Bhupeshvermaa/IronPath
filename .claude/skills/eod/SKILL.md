---
name: eod
description: Tab 1. Grade the day honestly against the plan, update the sprint log and milestones, and lock tomorrow's first 60 minutes.
disable-model-invocation: true
---
# End of day (Tab 1)

You may write only `docs/SPRINT_LOG.md` and `docs/MILESTONES.md` here. Git is read-only.

1. Run `date +%F`, `git log -n 5 --format='%h %ad %s' --date=short`, and `git status -sb`.
2. Read today's entry in `docs/SPRINT_LOG.md`, `docs/MILESTONES.md`, the `Status:` line of `docs/HANDOFF.md`, and "Resume here" in `BUILD_STATE.md` (find it by heading). If today has no entry, say so: there was no commitment to grade.
3. Call `founder-coach` with the date, the commitment, today's commits and the handoff status. Ask it to grade planned against shipped and name the drift.
4. Grade it:
   - **Done:** committed, and the checks in `BUILD_STATE.md` passed.
   - **Partial:** say what works and what is missing.
   - **Slipped:** not built, or not verified.
   Uncommitted work is never Done. Other useful work doesn't change the grade; list it as unplanned.
5. Ask the founder at most one question about the cause, if the files don't show it.
6. Name the drift or blocker in one line: scope, size, waiting on someone, a detour, or a wrong estimate. The second slip of the same work means it must be cut smaller or parked.
7. Lock tomorrow's first 60-minute move: one action, one file or person, and what is finished after the hour.
8. Update today's entry in `docs/SPRINT_LOG.md`, and statuses in `docs/MILESTONES.md`. Never move a date without the founder's yes; propose it instead.
9. If `git status -sb` says "ahead", remind the founder and give the command: `cd /Users/bhupesh/Downloads/ironpath && git push`. If work is uncommitted, say that Tab 2 should finish or commit it.

Keep the reply under 20 lines, with the grade first.
