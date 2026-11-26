"""Helpers for the tests of uploads and background jobs: a worker with stand-ins for the models.

The database is real (PostgreSQL, the service's tables and the engine's), the files are real
files in the test's own folder, and the engine really parses, chunks, saves and searches.
Only two things are stand-ins: the embedding model (a checksum of the words) and the language
model (it says what the test scripted). No test needs a GPU, a model file or a second process.
"""

from __future__ import annotations

from prooflayer_fakes import HashEmbedder
from test_prooflayer_pipeline import ScriptedClient, claim, drafted

from prooflayer.generate import LLMError

PAPER = (
    b"Calcination of nickel catalysts\n\n"
    b"The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours "
    b"in air.\n\nThe catalyst contained 5 wt% nickel on alumina.\n\n"
    b"No lead was added to the catalyst."
)
OTHER_PAPER = (
    b"Membrane notes\n\nThe membrane was calcined at 300 C for 9 hours in nitrogen.\n\n"
    b"The membrane rejected 97 percent of the salt."
)
QUESTION = "At what temperature were the pellets calcined?"
CALCINED = claim(
    "The pellets were calcined at 800 C for 4 hours.", "calcined at 800 C for 4 hours in air"
)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

__all__ = ["CALCINED", "OTHER_PAPER", "PAPER", "PNG", "QUESTION", "Jobs", "claim", "drafted"]


class WideHashEmbedder(HashEmbedder):
    dimension = 384  # the PostgreSQL vector column is made for 384 numbers (bge-small)


def model_down() -> LLMError:
    return LLMError("cannot reach the model server at http://127.0.0.1:1/v1", kind="transport")


class Jobs:
    """A worker on a test application, and the model replies it will be given."""

    def __init__(self, cloud, **worker_arguments):
        from prooflayer.store.postgres import PostgresStore
        from prooflayer_cloud.worker import Worker

        self.cloud = cloud
        self.replies: list = []  # what the pretend model says next: a dict, or an exception
        self.clients: list[ScriptedClient] = []  # one per question, as in the real service
        self.store = PostgresStore(cloud.url)
        self.arguments = {
            "store": self.store,
            "embedder": WideHashEmbedder(),
            "client_factory": self._client,
            "clock": cloud.clock,
            **worker_arguments,
        }
        self.worker = Worker(cloud.db, cloud.settings, name="worker-1", **self.arguments)

    def _client(self) -> ScriptedClient:
        self.clients.append(ScriptedClient(*self.replies))
        self.replies = []
        return self.clients[-1]

    def another_worker(self, name: str = "worker-2"):
        from prooflayer_cloud.worker import Worker

        return Worker(self.cloud.db, self.cloud.settings, name=name, **self.arguments)

    def drain(self, limit: int = 20) -> list[dict]:
        """Run jobs until none is due. Returns the jobs as they ended."""
        ran = []
        while len(ran) < limit and (job := self.worker.run_once()) is not None:
            ran.append(job)
        return ran

    def upload(self, client, headers, data: bytes = PAPER, **params):
        return client.post(
            "/v1/documents",
            params={"filename": "paper.txt", **params},
            content=data,
            headers={**headers, "Content-Type": "application/octet-stream"},
        )

    def close(self) -> None:
        self.store.close()
