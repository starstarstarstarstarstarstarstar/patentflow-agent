# Frozen checker versions

Byte-for-byte copies of each past `src/prooflayer/verify/rules.py`, so any earlier score can be
re-run exactly. They look like duplicated code on purpose: a gate locks the sha256 of the file it
scored, and editing a copy would make that score unreproducible. Do not refactor them. The live
checker is `src/prooflayer/verify/rules.py` (version 8).
