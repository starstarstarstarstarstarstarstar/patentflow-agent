"""Where uploaded files live on disk: `<upload_dir>/<owner id>/<sha256 of the bytes>`.

Nothing in that path comes from the sender. The owner id is the 32 hexadecimal characters
the database made for the account, and the file name is the SHA-256 the SERVER computed from
the bytes. The name the sender typed ("report.pdf", or "../../etc/passwd") is stored in a
database column and shown back, and is never used to open anything.

The service has no route that serves files from a folder, so there is no "web root" a file
could be dropped into: the only way to the bytes is through code that checks the owner first.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_OWNER = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def upload_path(root: Path, owner_id: str, sha256: str) -> Path:
    # Both values are made by this service. They are checked anyway: if a bug ever let other
    # text reach this line, it must fail here and not become a path outside the folder.
    if not _OWNER.fullmatch(owner_id) or not _SHA256.fullmatch(sha256):
        raise ValueError("not an owner id and a SHA-256")
    return root / owner_id / sha256


def save_upload(root: Path, owner_id: str, sha256: str, data: bytes) -> Path:
    """Write the bytes for this owner. Writing the same file again changes nothing."""
    target = upload_path(root, owner_id, sha256)
    # 0o700 / 0o600: only the account the service runs as may read users' files.
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Written under a temporary name and then renamed. A rename is one step for the operating
    # system, so the worker can never open a half-written file under the final name.
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".part-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target


def remove_upload(root: Path, owner_id: str, sha256: str) -> None:
    upload_path(root, owner_id, sha256).unlink(missing_ok=True)
