# PatentFlow on ProofLayer: what runs through the engine, and how to switch it

Build step 15, 2026-11-26. PatentFlow is the first application on the engine. This page says
which parts of a PatentFlow run can go through the engine, which setting switches each part,
what the defaults are and why. The numbers behind the defaults are in
[EVAL.md](EVAL.md), section 6. Read its "what this does not show" before quoting anything.

## The picture

```
                     PatentFlow run (plan, retrieve, extract, verify, summarise)
                                      |
        +-----------------------------+------------------------------+
        |                             |                              |
  which passages of a          is this fact backed            the request to
  long document go to          by its quote?                  the model
  the model?
        |                             |                              |
   setting                       setting                         setting
   PATENTFLOW_ENGINE_RETRIEVAL   PATENTFLOW_ENGINE_RETRIEVAL     PATENTFLOW_ENGINE_LLM
        |                             |                              |
  off: CorpusIndex              off: check_fact                off: patentflow.llm.openai_compat
  on:  engine KeywordRetriever  on:  engine Claim ->           on:  engine OpenAICompatibleClient
       over the document's           RuleVerifier ->                (through EngineLLMClient)
       chunks                        Verification
                                 (the same rule code on
                                  both sides, step 08)
```

With `PATENTFLOW_ENGINE_RETRIEVAL=on` every document a run keeps is also saved in an engine
store (one SQLite file, `PATENTFLOW_ENGINE_STORE_PATH`, default
`var/patentflow_engine.sqlite3`): the document as one page whose blocks are the passages, and
one chunk per passage. A quote that the checker finds then has an exact place: page 1, from
one character offset to another.

## The settings

| Setting | Values | Default | What `on` changes |
| --- | --- | --- | --- |
| `PATENTFLOW_ENGINE_RETRIEVAL` | `off`, `on` | `on` | Passages of a long document are ranked by the engine's keyword retriever; kept documents are saved in the engine store; facts are checked through the engine's `RuleVerifier`. |
| `PATENTFLOW_ENGINE_LLM` | `off`, `on` | `on` | Model requests are sent by the engine's model client. Ignored (the old client is used) when `PATENTFLOW_LLM_STRUCTURED_OUTPUT` is false or the backend is `mock`. |
| `PATENTFLOW_ENGINE_STORE_PATH` | a file path | `var/patentflow_engine.sqlite3` | Where the engine store is. Only read when the first setting is `on`. |

Why both defaults are `on`: the rule was written down before the results came in (a setting
becomes the default only if every recorded arm that has it on matches at least as many
required facts as the old path, with no failed question, and the checker's verdicts are the
same on all 200 benchmark items). Four arms on 4 questions each matched 7 of 17 facts; the
verdicts are the same on 200 of 200. That is "no loss found on 4 questions", not "shown to be
as good": one question lost a fact, another gained one, and 41 fewer claims were reported.
To go back: set both to `off`.

The old path stays in the code and is chosen by `off`. Nothing was deleted.

```
PATENTFLOW_ENGINE_RETRIEVAL=on PATENTFLOW_ENGINE_LLM=on .venv/bin/patentflow run "your question"
```

## The code

| File | What it is |
| --- | --- |
| `src/patentflow/engine_bridge.py` | The one place where PatentFlow's classes and the engine's meet. `to_engine` (document to page and chunks), `fact_to_claim`, `verification_from_claim`, and `EngineBridge` (`add`, `rank_passages`, `check_fact`, `claims`). |
| `src/patentflow/llm/engine_client.py` | `EngineLLMClient`: PatentFlow's `LLMClient` interface on top of the engine's client. |
| `src/patentflow/config.py` | The three settings. |
| `src/patentflow/pipeline/orchestrator.py` | Three `if self.engine_on:` branches: in `stage_retrieve` (save), `_select_passages` (rank), `stage_verify` (check). |
| `src/patentflow/llm/__init__.py` | `get_llm` picks the client. |
| `tests/test_engine_bridge.py` | 16 tests. The whole offline run is done on both paths and must give the same facts and the same verdicts. |
| `benchmarks/prooflayer/patentflow_on_engine.py` | The comparison that needs no model. |
| `benchmarks/prooflayer/run_step15_arm.sh`, `step15_table.py` | The recorded runs and their table. |

## Three things that are easy to get wrong

1. **Passages are ranked inside a small index of their own document, not inside the big
   store.** BM25 gives a rare word more weight than a common one, and SQLite counts "rare"
   over everything in the index. Ranked inside the shared store, the order would depend on
   which other documents happen to be saved there, and the same run could choose different
   passages on another day. So `EngineBridge.rank_passages` puts one document's chunks into
   an in-memory store, ranks, and throws it away. The old path did the same with a fresh
   `CorpusIndex` per document.
2. **The engine's query is "any of these words"; the old query is "any of these phrases".**
   The plan's term `interfacial polymerization` was one phrase for the old index and is two
   words for the engine. The two paths therefore keep different passages for almost every
   document (EVAL.md section 6 counts it). This is a real difference in behaviour, not a bug.
3. **The checker gives the same verdict on both paths because it is the same rule code**
   (it moved to the engine in step 08). What the engine path adds is the place of the quote,
   kept on `EngineBridge.claims[fact_id].evidence[0].spans` while the process runs.

## What is not done

- The place of each quote (the spans) is not written into the saved run, the report or the
  review page. `Verification` has no field for it, and adding one changes PatentFlow's saved
  runs; that is a separate change. Today the spans exist in memory during the run only.
- The engine store holds documents and chunks. It holds no vectors (no embedding is made on
  this path) and no answers.
- Only the keyword retriever was tried for choosing passages. The hybrid retriever, which
  looked best on whole documents in step 11, would need every passage of every document
  embedded during the run. Not tried, not measured.
- PatentFlow's document search (which documents a question gets) is unchanged on both paths.
  It still goes to PatentFlow's own provider and index. The engine's document retrievers were
  compared with it in step 11 (EVAL.md section 3) and were not told apart from it.
- `EngineLLMClient` offers no free-text call. PatentFlow's pipeline never makes one.
- The art-search index of weekly patent files, the prosecution reader and the review page
  were not touched.
