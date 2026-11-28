# Second opinion on the gate-1 items (development only, 2026-11-28)

After gate 1 was scored, its 150 items became DEVELOPMENT data. Nothing here is a gate result.

## Judge version 2 as a second opinion

`judge_gate1.py` runs judge version 2 (qwen/qwen3.6-27b, frozen prompt) blind to the labels. Of the 112 facts checker
version 7 releases:

- it stops **0 of the 6** the owner marked wrong;
- it stops **18 of the 106** the owner marked correct;
- 26 items were judged twice (two runs overlapped by accident), and every one got the same label both times.

Verdict: judge version 2 does not help. It accepts the same shape the owner rejects.

## The shape the owner rejects

All 6 wrong releases have the same shape: the statement is the whole quote with extra words in front ("the TiCl4 was" +
quote). No fact the owner marked correct has that shape. Counts on the 112: `same` 80 correct, `other` 25 correct,
`quote inside, more words` 1 correct, `prefix+quote` 6 wrong.

- **Caveat:** the shape was found on these items, and there are only 6 of them. A rule built on it must be scored on a new sample (GATE-V2).
- **Size:** of the 1,057 test-pool facts version 7 releases, 59 have the shape (5.6%).
- **AI labels disagree:** the AI tuning labels called 11 of the tuning-pool facts with this shape correct, so the AI labeller
  reads guide 1.1 differently from the owner here.
