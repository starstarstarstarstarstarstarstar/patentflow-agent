"""A store of model replies, keyed by everything that can change a reply (off by default).

Why (2026-11-27): the 16-question benchmark spends 84% of its time in the extract stage, and a
rerun of the same question sends many requests that were already answered. With
`PATENTFLOW_LLM_CACHE=on` an identical request is answered from this store.

What the key covers, so that a stored reply is only used where a fresh call would have been
asked the very same thing:
- the full request body: model id, both messages (so the prompt template, the question, the
  extraction targets and the document text are all in it), temperature, max_tokens and the
  response schema sent to the server;
- the loaded model as the server reports it: id, architecture, quantisation, format and the
  loaded context length (`GET /api/v0/models/<id>` on LM Studio), plus the server's base URL;
- the client's own options that change what comes back: thinking-text stripping, the
  early-stop mode, and how many extract requests run at once (the server batches concurrent
  requests, and on this machine a batched reply is NOT the same text as the reply to the same
  request sent alone; docs/patentflow/BENCHMARK-SPEED.md section 2);
- a format version, so a change to this file can retire old entries.

What it does NOT promise: the local server is not deterministic for every request (batched
requests differ; see above), so a stored reply reproduces ONE earlier fresh call, not every
possible one. Sent alone at temperature 0 on the same load, the same request gave the same text
in every repeat made on 2026-11-27.

What is stored: the raw reply text, its token counts and its finish reason. Errors (HTTP,
transport, timeout) are never stored. A reply cut at the token limit IS stored: what the
pipeline does with a reply depends on its text alone, so a stored cut reply is handled exactly
as the fresh one was.

Writes go to a temporary file in the same folder and are moved into place with `os.replace`,
which is atomic on one filesystem: two processes or threads writing the same key at once both
leave a complete file, never a torn one.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

FORMAT = 1


@dataclass
class CachedReply:
    text: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str | None


def request_key(body: dict[str, Any], identity: dict[str, Any]) -> str:
    """sha256 of the canonical JSON of the request body and everything else that shapes it."""
    blob = json.dumps(
        {"format": FORMAT, "body": body, "identity": identity},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ReplyCache:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> CachedReply | None:
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        if data.get("format") != FORMAT or data.get("key") != key:
            return None
        return CachedReply(**data["reply"])

    def put(self, key: str, reply: CachedReply) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"format": FORMAT, "key": key, "reply": asdict(reply)}, ensure_ascii=False
        )
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise
