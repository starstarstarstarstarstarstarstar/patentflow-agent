#!/usr/bin/env bash
# Calls every endpoint of the engine's API with curl and prints each command and its reply.
# The worked examples in docs/prooflayer/API.md are taken from this script's output.
#
# Before running: start the API (see docs/prooflayer/API.md, "Run it") with
#   PROOFLAYER_API_REGISTER_ROOT=data/samples
# fetch the sample papers (python -I benchmarks/prooflayer/fetch_samples.py), and load a model
# for the two "ask" calls. Usage: bash benchmarks/prooflayer/api_tour.sh [http://127.0.0.1:8640]
#
# What is printed is the real reply with two cuts, made by the jq filter below so that a page
# of text does not fill the screen: a string longer than 160 characters is cut and says how
# long it was, and a list longer than 3 items shows its first 2 and says how many more.
set -u
BASE="${1:-http://127.0.0.1:8640}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TRIM='walk(if type == "string" and length > 160 then .[0:160] + "...(cut; \(length) characters)"
           elif type == "array" and length > 3 then .[0:2] + ["...(\(length - 2) more)"]
           else . end)'

call() {  # call "title" curl-arguments...
  echo; echo "### $1"; shift
  printf '$ curl -s'
  for a in "$@"; do
    case "$a" in
      *[!A-Za-z0-9_./:=@-]*) printf " '%s'" "$a" ;;  # quote what a shell would misread
      *) printf ' %s' "$a" ;;
    esac
  done
  echo
  code="$(curl -s -o "$TMP/body" -w '%{http_code}' "$@")"
  echo "HTTP $code"
  jq "$TRIM" "$TMP/body" 2>/dev/null || cat "$TMP/body"
}
field() { jq -r "$1" "$TMP/body"; }
JSON='Content-Type: application/json'

call "health" "$BASE/health"

call "upload a PDF, do not wait" -X POST --data-binary @data/samples/2503.01022/2503.01022v1.pdf \
  "$BASE/v1/documents?filename=2503.01022v1.pdf"
INGEST="$(field .ingest_id)"; FUSION="$(field .document_id)"

call "ingest status (asked at once)" "$BASE/v1/ingests/$INGEST"
n=0
until [ "$(curl -s "$BASE/v1/ingests/$INGEST" | jq -r .status)" != "embedding" ] && \
      curl -s "$BASE/v1/ingests/$INGEST" | jq -e '.status == "done" or .status == "failed"' >/dev/null \
      || [ $n -ge 120 ]; do sleep 1; n=$((n+1)); done
call "ingest status (after $n s of polling)" "$BASE/v1/ingests/$INGEST"

call "register a file that is on the server, and wait" -X POST -H "$JSON" \
  -d '{"path": "2409.16657/2409.16657v2.pdf", "collection": "default", "wait": true}' \
  "$BASE/v1/documents/register"

printf 'Kiln log, run 7.\n\nThe pellets were calcined at 800 C for 4 hours in air.\n\nThe furnace was then cooled to room temperature over 6 hours.\n' > "$TMP/kiln.txt"
call "upload a text file into another collection, and wait" -X POST --data-binary "@$TMP/kiln.txt" \
  "$BASE/v1/documents?filename=kiln.txt&collection=lab-notes&title=Kiln%20log&wait=true"

call "list ingests" "$BASE/v1/ingests?limit=2"
call "list documents, first page of 2" "$BASE/v1/documents?limit=2"
call "list documents, second page" "$BASE/v1/documents?limit=2&offset=2"
call "one document" "$BASE/v1/documents/$FUSION"
call "the blocks of page 1 (3 of them)" "$BASE/v1/documents/$FUSION/pages/1?limit=3"

QUERY='band gap of lead-free chalcogenide perovskites'
call "search by words" -X POST -H "$JSON" \
  -d "{\"query\": \"$QUERY\", \"mode\": \"keyword\", \"top_k\": 2}" "$BASE/v1/search"
call "search by meaning" -X POST -H "$JSON" \
  -d "{\"query\": \"$QUERY\", \"mode\": \"vector\", \"top_k\": 2}" "$BASE/v1/search"
call "search by both, second page" -X POST -H "$JSON" \
  -d "{\"query\": \"$QUERY\", \"mode\": \"hybrid\", \"top_k\": 2, \"offset\": 2}" "$BASE/v1/search"
call "search by both, reranked, one collection" -X POST -H "$JSON" \
  -d "{\"query\": \"$QUERY\", \"mode\": \"hybrid\", \"rerank\": true, \"top_k\": 2, \"collection\": \"default\"}" \
  "$BASE/v1/search"

call "ask, plain pipeline" -X POST -H "$JSON" \
  -d "{\"question\": \"Which data modalities does LLM-Fusion combine?\", \"document_ids\": [\"$FUSION\"]}" \
  "$BASE/v1/ask"
ANSWER="$(field .answer.answer_id)"
call "read the saved answer" "$BASE/v1/answers/$ANSWER"

call "ask, agent" -X POST -H "$JSON" \
  -d '{"question": "What band gaps are reported for the Sn-based chalcogenide perovskites?", "workflow": "agent", "collection": "default"}' \
  "$BASE/v1/ask"
AGENT="$(field .answer.answer_id)"
call "the agent's trace" "$BASE/v1/answers/$AGENT/trace"

call "ask about something no document covers" -X POST -H "$JSON" \
  -d '{"question": "What is the boiling point of tungsten?", "collection": "nothing-here"}' "$BASE/v1/ask"

echo; echo "## Errors"
printf '\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR' > "$TMP/image.bin"
call "an image named like a PDF" -X POST -H 'Content-Type: application/pdf' \
  --data-binary "@$TMP/image.bin" "$BASE/v1/documents?filename=paper.pdf&wait=true"
head -c 26214401 /dev/zero > "$TMP/big.bin"
call "a file one byte over the limit" -X POST --data-binary "@$TMP/big.bin" "$BASE/v1/documents"
call "a field that fails validation" -X POST -H "$JSON" \
  -d '{"query": "kiln", "top_k": 500, "mood": "hopeful"}' "$BASE/v1/search"
call "a document that is not there" "$BASE/v1/documents/doc_0000000000000000"
call "a path that leaves the register folder" -X POST -H "$JSON" \
  -d '{"path": "../../pyproject.toml"}' "$BASE/v1/documents/register"
