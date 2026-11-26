"""The engine's own HTTP API (FastAPI). No sign-in: see `docs/prooflayer/API.md`.

Run it: `python -m prooflayer.api` (127.0.0.1:8640 unless `PROOFLAYER_API_HOST` / `_PORT` say
otherwise). Build it in code: `create_app(ApiSettings(...), store=..., client_factory=...)`.
"""

from prooflayer.api.app import create_app
from prooflayer.api.errors import ApiError, ErrorBody
from prooflayer.api.service import EngineService, detect_media_type
from prooflayer.api.settings import ApiSettings

__all__ = [
    "ApiError",
    "ApiSettings",
    "EngineService",
    "ErrorBody",
    "create_app",
    "detect_media_type",
]
