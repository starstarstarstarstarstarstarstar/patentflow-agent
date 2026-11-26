"""A pretend model server for looking at the front end. It is NOT a model.

    .venv/bin/python benchmarks/cloud/fake_model.py [PORT [HOST]]     (default 8612 127.0.0.1)

It speaks the one route the engine's client calls (`POST /v1/chat/completions`) and answers
by a fixed script, so that every state of the answer screen is certain to appear:

  claim 1  a sentence copied from passage 1, quoted word for word      -> the checker keeps it
  claim 2  the same kind of quote, with a number the quote does not have -> the checker must
           throw it out (a planted fault)
  claim 3  a quote that is in no passage at all                         -> thrown out too

A question that holds the word "abstain" gets "the passages do not answer this".

Nothing an answer made this way says about a document means anything, and nothing here
measures the checker. It exists so the screens can be looked at without a GPU.
"""

from __future__ import annotations

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# How the engine numbers the passages in its prompt (prooflayer.generate.generator.user_prompt).
PASSAGE_START = re.compile(r"^\[(\d+)\](?: \(section: .*\))?$", flags=re.M)
WORDS_IN_A_QUOTE = 14


def passages_in(prompt: str) -> list[tuple[int, str]]:
    marks = list(PASSAGE_START.finditer(prompt))
    found = []
    for mark, following in zip(marks, [*marks[1:], None], strict=True):
        end = following.start() if following else len(prompt)
        found.append((int(mark.group(1)), prompt[mark.end() : end].strip()))
    return found


def quote_from(text: str) -> str | None:
    """The first run of words on ONE line of the passage, copied character for character."""
    for line in text.splitlines():
        words = list(re.finditer(r"\S+", line))
        if len(words) >= 8:
            return line[words[0].start() : words[min(len(words), WORDS_IN_A_QUOTE) - 1].end()]
    return None


def scripted_answer(prompt: str) -> dict:
    question = prompt.split("\n", 1)[0]
    if "abstain" in question.lower():
        reason = "The passages shown do not answer this (a scripted reply)."
        return {"answerable": False, "reason": reason, "claims": []}
    quotes = [(n, quote_from(text)) for n, text in passages_in(prompt)]
    usable = [(n, q) for n, q in quotes if q]
    if not usable:
        return {"answerable": False, "reason": "No passage had a usable sentence.", "claims": []}
    first_n, first = usable[0]
    second_n, second = usable[1] if len(usable) > 1 else usable[0]
    return {
        "answerable": True,
        "reason": "",
        "claims": [
            {"statement": first, "passage": first_n, "quote": first},
            {
                "statement": f"{second} This was measured 4242 times at 987 K.",
                "passage": second_n,
                "quote": second,
            },
            {
                "statement": "The document proves that the method works in every case.",
                "passage": first_n,
                "quote": "the method has been proven to work in every single case without exception",
            },
        ],
    }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        user = next((m["content"] for m in body.get("messages", []) if m["role"] == "user"), "")
        content = json.dumps(scripted_answer(user))
        reply = {
            "model": "scripted-fake",
            "choices": [
                {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": len(user) // 4, "completion_tokens": len(content) // 4},
        }
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:  # keep the terminal quiet
        return


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8612
    # This machine only, unless a second argument says otherwise (the end-to-end container
    # passes 0.0.0.0, because there the caller is another container).
    host = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
    ThreadingHTTPServer((host, port), Handler).serve_forever()
