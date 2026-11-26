"""The engine's plain pipeline reading 24 chunks for a question, where the default reads 8.

A VARIANT for one EvalBench comparison (docs/prooflayer/EVAL.md section 4), not a new default.
The only two things that differ from `evalbench.adapters.prooflayer:ProofLayerAdapter` are
written below; both land in the manifest of the recorded run.

Run it (one line):

    PROOFLAYER_LLM_TIMEOUT_S=300 PYTHONPATH=benchmarks/prooflayer .venv/bin/python -m evalbench.cli run
    --dataset datasets/patent-chem-v1 --tier recorded --repeats 3 --quantisation Q4_K_M
    --adapter plain_k24_adapter:ProofLayerK24Adapter --out var/evalbench/recorded/NAME.json
"""

from evalbench.adapters.prooflayer import ProofLayerAdapter

TOP_K = 24
# 24 chunks of at most 1,200 characters. About 8,000 tokens: fits a 16,384-token window
# beside the instructions and 1,500 tokens of answer.
CONTEXT_CHARS = 30_000


class ProofLayerK24Adapter(ProofLayerAdapter):
    name = "prooflayer-k24"

    def __init__(self, **settings) -> None:
        super().__init__(answer_top_k=TOP_K, answer_context_chars=CONTEXT_CHARS, **settings)
