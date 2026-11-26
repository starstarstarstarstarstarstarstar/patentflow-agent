# ProofLayer retrieval: how chunks are found

Build step 11, 2026-11-26. Code: `src/prooflayer/retrieve/`. Tests:
`tests/test_prooflayer_retrieve.py`. Measured results: `docs/prooflayer/EVAL.md` section 3.
This page says what was built and what is NOT known. It holds no quality figure of its own.

## The idea in plain words

A question comes in, and the engine has to hand back the few chunks of text most likely to
answer it. There are two ways to look, and they fail in different places:

- **Keyword search** looks for the question's words. It is exact about rare words (a compound
  name, a number) and blind to a different wording ("removes salt" against "desalination").
- **Vector search** compares meaning. A model turns the question and every chunk into a list
  of 384 numbers; texts about the same thing get lists that point the same way. It finds other
  wordings and can miss the one chunk that holds the exact rare word.

**Hybrid** search runs both and merges the two lists. A **reranker** then reads the question
together with each of the best chunks and reorders them.

## The parts

| Part | Class | What it does |
| --- | --- | --- |
| Embedding model | `OnnxEmbedder` | BAAI/bge-small-en-v1.5 from its ONNX file, on the processor. `embed(texts, role="query" or "passage")` gives one row of length 1 per text. A question gets the model's instruction sentence in front, a passage does not. Text is cut at 512 tokens. |
| Keyword | `KeywordRetriever(store, store.keyword_index)` | Asks the store's keyword index. The score is BM25 on SQLite and `ts_rank` on PostgreSQL (not the same thing: `docs/prooflayer/STORE.md`). |
| Vector | `VectorRetriever(store, store.vector_index, embedder)` | Embeds the question, asks the store's vector index. The score is the cosine similarity. |
| Hybrid | `HybridRetriever([keyword, vector], depth=50)` | Takes `depth` chunks from each, merges by reciprocal rank fusion. |
| Reranker | `OnnxCrossEncoderReranker`, `RerankingRetriever(first, reranker, depth=50)` | cross-encoder/ms-marco-MiniLM-L-6-v2 reorders the first retriever's `depth` chunks. OPTIONAL, off by default. |

Every hit is a `RetrievedChunk`: the chunk itself (with its page and character offsets), a
score, a rank from 1, and the name of the retriever that produced it. `component_scores`
keeps what each part said: for a hybrid hit the share each list gave, for a reranked hit the
first retriever's score beside the reranker's.

## Reciprocal rank fusion, worked by hand

The scores of two retrievers cannot be added: a BM25 score of 14 and a cosine of 0.7 are
different units. Their ranks can. Each list gives a chunk `1 / (60 + rank)` points and the
points are summed.

    keyword list: a, b, c        vector list: c, a, d

    a = 1/61 + 1/62 = 0.03252    (first and second)
    c = 1/63 + 1/61 = 0.03227    (third and first)
    b = 1/62        = 0.01613    (second in one list only)
    d = 1/63        = 0.01587

    fused order: a, c, b, d

That exact example is `test_rank_fusion_by_hand`. The constant 60 is the usual one from the
paper that introduced the method (Cormack, Clarke and Buettcher, 2009). It was not tuned here.

## The reranker and its status line

    .venv/bin/python -c "from prooflayer.retrieve import reranker_status; print(reranker_status())"

prints `INSTALLED: cross-encoder/ms-marco-MiniLM-L-6-v2 snapshot ...` or
`NOT INSTALLED: ...` with the reason. The engine never downloads a model. To fetch it once
(about 90 MB): `.venv/bin/python -I benchmarks/prooflayer/fetch_reranker.py`. Without it
everything else works, the reranker tests skip with the reason, and the EvalBench adapter
reports `pl_hybrid_rerank` as not built instead of running something else under that name.

## One embedding model, in one place

PatentFlow's art search used the same model through its own class. That class,
`patentflow.artsearch.vectors.QueryEncoder`, is now a subclass of `OnnxEmbedder` and adds
only its old default argument. `test_patentflow_encoder_is_the_engine_embedder_and_its_numbers_did_not_change`
keeps a line-for-line copy of the old code and holds the new against it on three texts, as a
question and as a passage: no number differs by more than 0.000001.

## How the tests know the right answer

A test that copies whatever the code returned proves nothing. The retrieval tests use five
one-sentence documents and a stand-in embedder that knows five words, one axis per word, so
every cosine can be worked out on paper (a chunk with "copper" and "furnace" seen from the
question "copper" scores 1/sqrt(2) = 0.7071). They run on SQLite and on PostgreSQL.

## Limits: what is not known

- **No expert relevance label exists.** Every retrieval figure in `EVAL.md` is graded by an
  AI judge that cannot be calibrated, on AI-written questions nobody reviewed. None of them
  says which retriever is better for a person.
- **The reranker was trained on web search questions**, not on patents or papers.
- **Chunk size and overlap were not compared.** One setting was run (1200 characters, 150
  overlap). This was owed by this step and is still owed.
- **PostgreSQL was measured for keyword search only.** `ts_rank` against SQLite's BM25 on
  the benchmark: not told apart (`EVAL.md` section 3). Vector search through pgvector's
  approximate index was not measured against SQLite's exact search.
- **Text longer than 512 tokens is cut** before embedding. The default chunk (1200 characters)
  is usually shorter, but a chunk of dense formulas or numbers can be longer in tokens; how
  many chunks were cut was not counted.
- **Vector search on SQLite compares the question with every stored vector.** That is exact
  and fine for tens of thousands of chunks. It was not timed on anything larger.
- **The hybrid's depth and the constant 60 were not tuned**, and equal fused scores are
  ordered by chunk id, which is arbitrary.
- **No speed figure was measured** for a search, an embedding or a rerank.
