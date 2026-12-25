# Final live run of the Implementation phase on the HRM project (specs 44, 45 and 47)

RUN-0025, stack `nestjs-react`, on a copy of PRJ-001 ("HRM"). **Status: `done`** on 2026-12-25 with MasterBA 79346e3 and Claude models through Claude Code (Opus 5.6 strong, Sonnet 5.6 standard, Haiku 5.5 light). It is the same run as in [the first live run](2026-12-12-impl-timesheet-ja.md), resumed after each fix of the harness; earlier parts used other models. The owner's real project was not touched.

## Result

| Level | Passed | Failed | Manual |
|---|---|---|---|
| UT | 110 | 0 | 0 |
| IT | 28 | 0 | 3 |
| ST | 44 | 0 | 5 |

- Line coverage: application 96.95%, domain 93.54% (limit 80%), frontend 79.16%, infrastructure 39.41%, interface 26.76% (no limit).
- The last review of the step and the access sweep hold no blocker.
- Tokens: 34,450,348 counted, plus 1,022,769 of a killed process that no counter holds: 35,473,117 in all, over 55 resumes. This is the cost of finding the faults of the harness on a paid run, not the price of a project of this size. The reference project (spec 47 section 7.3) took 835,000 tokens for four slices without a stop.
- The last resume: 5 model calls, 343,815 tokens, 8 minutes. The one before it, with the same two findings, used 752,380 tokens without an end (spec 47 section 6.13).

## The built system in use

It was started with Docker Compose and used with one account per role. Sign-in, rights per role, the internal-network check, times in Japanese time and the log of a refused update work as designed. What using it showed (at the time of the run; findings 1 to 4 and the menu of 5 are fixed by spec 49, the codes of 5 and finding 6 by spec 50):

| # | Finding | Where the cause is |
|---|---|---|
| 1 | A search of the operation log by day takes UTC days: 09:00 to 08:59 of the next day in Japan | the rule on local time in the stack conventions names opening hours and closing dates, not a day a user searches by |
| 2 | The employee search still has birth date and hire date, which DR-0092 took out | the DR reached the Detail Design, but the Basic Design and an ST case still ask for them; the code follows the ST case, so every test passes |
| 3 | `compose.yaml` and `.env.example` do not carry every variable the code reads (first HR account, a key of the reference API) | the scaffold is fixed; nothing compares it with what the code reads |
| 4 | The README names only the administrator, who can open no business screen | same as 3 |
| 5 | The menu shows every entry to every role; the menu page is empty; lists show codes instead of names | no rule for the frontend, and no test case looks at it |
| 6 | Tables are created by the ORM's `synchronize`, there are no migrations | left open by spec 44 |
| 7 | The administrator can create accounts by API only | the design has no such screen |
