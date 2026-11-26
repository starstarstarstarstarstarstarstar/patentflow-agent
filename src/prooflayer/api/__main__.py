"""`python -m prooflayer.api`: start the engine's API with the settings from the environment."""

from __future__ import annotations

import uvicorn

from prooflayer.api.app import create_app
from prooflayer.api.settings import ApiSettings


def main() -> None:
    settings = ApiSettings()
    # One process. The ingest records are kept in this process's memory, so several worker
    # processes would each know only their own ingests.
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
