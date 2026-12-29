---
name: solve
description: Tab 1. Find the root cause of a bug, product friction or architecture question, read-only, and propose the simplest deterministic fix.
argument-hint: "[the problem]"
disable-model-invocation: true
---
# Solve (Tab 1)

Problem: $ARGUMENTS

Read-only until step 7. No edits, no migrations, no real model calls. In the database only `SELECT`, on the local dev database, and never print secrets or `.env` values.

1. Restate the problem in one sentence: what happens, what should happen, who meets it. If a screenshot is attached, match each visible part to its source file and state. If you can't tell what is wrong, ask one question.
2. Check `docs/DECISION_LOG.md`, `CLAUDE.md`, `.claude/rules/` and "Broken right now" in `BUILD_STATE.md`: it may be intended, or already known.
3. Trace it through the real code: screen, API, pipeline stage, database. Cite `file:line`.
4. Name the root cause and the evidence. Separate what you confirmed from what you suspect, and say what would settle a suspicion. For a question, answer it with the trade-off that decides it.
5. Propose the simplest fix, in this order: remove something, fixed rule or wording, data or constraint, new code, and a model only if none of these can do it. Mention a second option only if the choice is real.
6. Say what the fix could break, whether it touches a safety rule or a † item, and whether it must happen before the next milestone. If not, suggest the Parking Lot.
7. Ask for approval. After the yes, and only if the `Status:` in `docs/HANDOFF.md` is `IDLE` or `DONE`, write a tight patch brief there: cause, fix, files, out of scope, the test that fails today and passes after. Set `Status: READY_FOR_BUILD`. If a slice is active, keep the brief in the chat and say so.
8. End with: "Run `/build-slice` in Tab 2."
