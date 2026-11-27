"""Stop a streamed reply that is running away (off by default: `PATENTFLOW_LLM_EARLY_STOP`).

Why (2026-11-27): in the round 2 rerun 7 of 313 extract replies ran to the 6000-token limit and
cost 592 s. A reply cut at the limit is not valid JSON, so the pipeline throws it away and asks
again (or splits the batch). Stopping such a reply early saves the rest of its tokens and
changes nothing else: an early-stopped reply is also unclosed JSON, so it is rejected with the
same message and handled the same way.

The catch is to stop ONLY replies that would have been cut anyway. A reply that is long but
finishes is valid and its facts are kept; stopping it loses them. Two rules, both looking only
at the JSON string being written at that moment (a statement, a quote, a value):

- "loop": the string is at least LOOP_MIN_FIELD characters long and its last LOOP_TAIL
  characters already occur LOOP_REPEATS times in it, and that tail is NOT in the prompt. A model
  stuck repeating itself writes text it was never given; a model copying a repetitive claim
  (chemical Markush groups repeat) is copying text that IS in the prompt, and is left alone.
- "overcap": "loop", or the string is longer than OVERCAP_CHARS, the largest length any fact
  field is allowed (`ExtractedFact.quote`, 2000). Such a fact is dropped by validation anyway,
  but the rest of the reply is not, so this rule CAN lose facts from a reply that would have
  finished (measured on the stored replies: docs/patentflow/BENCHMARK-SPEED.md section 4).

`RunawayDetector.feed` takes the reply as it streams in and returns the reason to stop, or None.
`first_trigger(text, prompt, mode)` runs the same detector over a finished reply, for replaying
stored replies.
"""

from __future__ import annotations

LOOP_MIN_FIELD = 400
LOOP_TAIL = 60
LOOP_REPEATS = 3
OVERCAP_CHARS = 2000
MODES = ("off", "loop", "overcap")


class RunawayDetector:
    def __init__(self, prompt: str, mode: str):
        if mode not in MODES:
            raise ValueError(f"unknown early-stop mode {mode!r}")
        self.prompt = prompt
        self.mode = mode
        self.text = ""
        self._in_str = False
        self._esc = False
        self._str_start = 0  # index in self.text where the open string's content starts
        self._next_loop_check = 0

    def feed(self, chunk: str) -> str | None:
        if self.mode == "off":
            self.text += chunk
            return None
        base = len(self.text)
        self.text += chunk
        for i, ch in enumerate(chunk, start=base):
            if self._in_str:
                if self._esc:
                    self._esc = False
                elif ch == "\\":
                    self._esc = True
                elif ch == '"':
                    self._in_str = False
            elif ch == '"':
                self._in_str = True
                self._str_start = i + 1
                self._next_loop_check = self._str_start + LOOP_MIN_FIELD
        if not self._in_str:
            return None
        field_len = len(self.text) - self._str_start
        if self.mode == "overcap" and field_len > OVERCAP_CHARS:
            return f"overcap: a string field passed {OVERCAP_CHARS} characters"
        if len(self.text) >= self._next_loop_check:
            # Checked at most every 50 characters, so a long reply costs little.
            self._next_loop_check = len(self.text) + 50
            field = self.text[self._str_start :]
            tail = field[-LOOP_TAIL:]
            if field.count(tail) >= LOOP_REPEATS and tail not in self.prompt:
                return f"loop: the last {LOOP_TAIL} characters of a field repeat in it"
        return None


def first_trigger(text: str, prompt: str, mode: str, step: int = 16) -> tuple[int, str] | None:
    """(characters read when the detector fired, reason) for a finished reply, or None."""
    d = RunawayDetector(prompt, mode)
    for i in range(0, len(text), step):
        why = d.feed(text[i : i + step])
        if why:
            return len(d.text), why
    return None
