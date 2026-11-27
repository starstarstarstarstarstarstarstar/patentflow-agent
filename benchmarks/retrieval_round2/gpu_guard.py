"""Is the graphics card free enough for the benchmark's runtime to mean anything?

Why: the round 2 rerun took 7,894 s against 4,485 s before, almost all of it the local model
generating slower. Nothing in the records said what else was on the card. On 2026-11-27 a live
run showed another program (a game) sharing the card, and an identical request ran at 69 to
79 tokens a second against about 130 in the server's logs for earlier days.

Two measurements, neither of which changes what the benchmark sends to the model:
- speed: a fixed neutral request, timed. It catches any cause, whatever program it is.
- who: `nvidia-smi pmon`, the share of the card's shader time taken by each process that is
  not the model server. It names the likely cause. Shares are rough (they depend on the clock
  speed the card is at), so only the speed decides pass or fail.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

# Effective tokens a second (completion tokens over extract + synthesize time) was 121.6 in the
# run before and 71.3 in the slow rerun; 100 lies between them.
FLOOR_TOK_S = 100.0
PROBE = {
    "messages": [
        {
            "role": "user",
            "content": "List 200 facts about common kitchen tools, one short sentence each.",
        }
    ],
    "temperature": 0.0,
    "max_tokens": 600,
    "stream": False,
}


def parse_pmon(text: str) -> list[tuple[int, str, float]]:
    """(pid, name, shader %) for each process row of `nvidia-smi pmon -s u`. "-" is zero."""
    columns: list[str] = []
    rows = []
    for line in text.splitlines():
        f = line.split()
        if line.startswith("#"):
            if "pid" in f:
                columns = f[1:]
            continue
        if not columns or len(f) < len(columns) or f[columns.index("pid")] == "-":
            continue
        sm = f[columns.index("sm")]
        name = " ".join(f[columns.index("command") :])  # last column; may hold spaces
        rows.append((int(f[columns.index("pid")]), name, 0.0 if sm == "-" else float(sm)))
    return rows


def is_model_server(pid: int) -> bool:
    """LM Studio's own processes, told apart by where their program file lives."""
    try:
        return "/.lmstudio/" in os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return False


def other_shares(
    rows: list[tuple[int, str, float]],
    samples: int,
    is_model_server: Callable[[int], bool] = is_model_server,
) -> dict[str, float]:
    total: dict[tuple[int, str], float] = defaultdict(float)
    for pid, name, sm in rows:
        if not is_model_server(pid):
            total[(pid, name)] += sm
    shares = {f"{n} (pid {p})": round(v / max(samples, 1), 1) for (p, n), v in total.items()}
    return dict(sorted(shares.items(), key=lambda kv: -kv[1]))


def pmon_sample() -> str | None:
    """One reading of about a second. None when the card cannot be read (no NVIDIA tool)."""
    try:
        p = subprocess.run(
            ["nvidia-smi", "pmon", "-c", "1", "-s", "u"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


class Watch:
    """Samples the card in the background while one question runs."""

    def __init__(self, every_s: float = 5.0):
        self.every_s = every_s
        self.rows: list[tuple[int, str, float]] = []
        self.samples = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            text = pmon_sample()
            if text is not None:
                self.rows += parse_pmon(text)
                self.samples += 1
            self._stop.wait(self.every_s)

    def __enter__(self) -> Watch:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def shares(self) -> dict[str, float]:
        return other_shares(self.rows, self.samples)


def probe_tok_s(base_url: str, model: str, repeats: int = 3) -> float:
    """Median tokens a second over a few copies of the fixed request."""
    import httpx

    rates = []
    for _ in range(repeats):
        t0 = time.monotonic()
        r = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions", json={**PROBE, "model": model}, timeout=300
        )
        r.raise_for_status()
        rates.append(r.json()["usage"]["completion_tokens"] / (time.monotonic() - t0))
    return round(statistics.median(rates), 1)


def wait_for_speed(
    probe: Callable[[], float],
    floor: float,
    wait_s: float,
    every_s: float = 60,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    note: Callable[[float], None] | None = None,
) -> tuple[bool, float]:
    """Probe until the speed reaches `floor` or `wait_s` runs out. Nothing is ever stopped."""
    deadline = clock() + wait_s
    while True:
        rate = probe()
        if rate >= floor:
            return True, rate
        if note:
            note(rate)
        if clock() + every_s > deadline:
            return False, rate
        sleep(every_s)


def effective_tok_s(result: dict) -> float | None:
    """Completion tokens over the two stages that call the model, from a stored result."""
    stages = result.get("stage_seconds") or {}
    busy = stages.get("extract", 0) + stages.get("synthesize", 0)
    tokens = result.get("completion_tokens") or 0
    return round(tokens / busy, 1) if busy and tokens else None


if __name__ == "__main__":  # who is on the card right now (no model request)
    rows, n = [], 0
    for _ in range(5):
        text = pmon_sample()
        if text is not None:
            rows += parse_pmon(text)
            n += 1
    print(f"{Path(__file__).name}: {n} samples, other processes: {other_shares(rows, n)}")
