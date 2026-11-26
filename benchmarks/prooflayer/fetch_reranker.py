"""Download the optional reranker model into the Hugging Face cache (about 90 MB, once).

    .venv/bin/python -I benchmarks/prooflayer/fetch_reranker.py

The engine never downloads a model by itself. This script is the one place that does, so that
"the reranker is installed" is always something a person chose to do. It needs the package
`huggingface_hub` (not a dependency of the project: `pip install huggingface_hub`). Nothing
about this machine or its user is sent: the request names the two public files and nothing else.
"""

from __future__ import annotations

import sys

REPO = "cross-encoder/ms-marco-MiniLM-L-6-v2"
FILES = ("tokenizer.json", "onnx/model.onnx")


def main() -> int:
    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        print("NOT INSTALLED: the package huggingface_hub is missing (pip install huggingface_hub)")
        return 1
    for name in FILES:
        try:
            print(hf_hub_download(REPO, name))
        except Exception as error:  # noqa: BLE001  (any failure: say it and stop, no fallback)
            print(f"FAILED {REPO} {name}: {type(error).__name__}: {error}")
            return 1
    from prooflayer.retrieve import reranker_status

    print(reranker_status())
    return 0


if __name__ == "__main__":
    sys.exit(main())
