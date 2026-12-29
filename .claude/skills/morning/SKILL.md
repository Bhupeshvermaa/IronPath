---
name: morning
description: Tab 1. Plan the day against the milestone dates and lock one must-ship outcome in the sprint log.
disable-model-invocation: true
---
# Morning (Tab 1)

You may write only `docs/SPRINT_LOG.md` here. Never touch code, `BUILD_STATE.md`, `CLAUDE.md` or git.

1. Get today's date with `date +%F`.
2. Read `docs/MILESTONES.md`, the last 3 entries of `docs/SPRINT_LOG.md`, `docs/HANDOFF.md`, and in `BUILD_STATE.md` only "Resume here", "Next Up" and "Later / Skip For Now" (find them by heading; the file is very long).
3. If dates that matter are still `YYYY-MM-DD`, ask for the nearest one first. Never guess a date.
4. Call the `founder-coach` agent. Give it today's date, the planned work and yesterday's slips. Ask for the schedule risk against the coming dates.
5. List external sign-offs that need a follow-up today: follow-up date today or past, or a deadline within 7 days and not `SIGNED_OFF`. For each: who, what to ask, and a message of two sentences the founder can send. Never send it yourself.
6. Propose **1 Must-Ship Outcome**, which can be finished and checked today, and at most 2 supporting tasks. Say what it moves on the next milestone.
7. Show the coach's verdict and its forcing question as they came. Wait for the founder's yes or change.
8. After the yes, add today's entry at the top of `docs/SPRINT_LOG.md` from its template and fill in only "Must-Ship Commitment". If today already has an entry, change that one.
9. End with the first step and its tab: `/plan-slice` here, or `/build-slice` in Tab 2.

Keep the reply under 25 lines.
