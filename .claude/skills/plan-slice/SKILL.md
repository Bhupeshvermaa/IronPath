---
name: plan-slice
description: Tab 1. Check that a slice belongs before the next milestone, settle its choices with the founder and write the approved spec to docs/HANDOFF.md.
argument-hint: "[what to build; empty = the next item in Next Up]"
disable-model-invocation: true
---
# Plan a slice (Tab 1)

Slice asked for: $ARGUMENTS

Code is read-only here. You may write only `docs/HANDOFF.md`, `docs/DECISION_LOG.md` and the Parking Lot in `docs/MILESTONES.md`.

1. Read the `Status:` line of `docs/HANDOFF.md`. If it is `READY_FOR_BUILD` or `IN_PROGRESS`, stop and ask: one slice at a time.
2. Read `docs/MILESTONES.md`, `docs/DECISION_LOG.md`, "Resume here" and "Next Up" in `BUILD_STATE.md`, and the matching sections of `docs/spec-v1.1.md` (find them by heading). Follow the agreed order unless the founder named something else.
3. Call `founder-coach` with today's date (`date +%F`) and the slice. On Park, show why and stop, unless the founder overrules it. On Trim, plan the smaller version.
4. Read the code the slice touches, and `.claude/rules/backend.md` or `frontend.md` for that side. Name real files and functions; never plan from memory.
5. Present the plan in plain words: what the user will see, what changes, what stays out, how it is checked. Say if it needs a migration, a package, a prompt change, a model call or an expert's sign-off (†).
6. Ask at most 3 concrete choices, each with a recommendation and what it costs. Don't ask what a settled decision already answers.
7. Wait for the yes. Then write every section of `docs/HANDOFF.md`, specific enough for a session that has not seen this chat. Under "Acceptance & Safety Checks" include safety holds, supportive mode, no answer, and deliberate breaks. Set `Status: READY_FOR_BUILD` last.
8. Add each locked choice to `docs/DECISION_LOG.md` (two lines, dated) and parked items to the Parking Lot.
9. End with: "Run `/build-slice` in Tab 2."
