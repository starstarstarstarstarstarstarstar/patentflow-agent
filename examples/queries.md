# Example questions

The offline corpus only covers sodium-ion anodes, so only the first group works without a key.

## Works offline

```bash
patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?"
patentflow run "What calcination temperatures and atmospheres are disclosed for hard carbon anodes in sodium-ion cells?"
patentflow run "What reversible capacities are reported for sodium-ion anode materials?"
```

## Needs the bulk XML index (real full text)

```bash
patentflow pgpub-download --file ipa261029.zip --ingest --keep "sodium|Na-ion"
patentflow run "What binders and electrolyte additives are disclosed for sodium-ion hard carbon anodes?" --provider uspto_bulk_xml
patentflow run "What precursors are used to make hard carbon for sodium-ion batteries, and at what pyrolysis temperatures?" --provider uspto_bulk_xml --date-from 2024-01-01
```

## With a local model

Add `--llm openai_compatible --model qwen/qwen3.5-9b` to any of the above.

## Example output

`examples/outputs/` holds an approved report from the first offline question, made with the mock
model. A reviewer excluded three facts (a graphite value from a background sentence, graphite
mentioned as prior art, and H2O2 labelled as a material) and edited two statements. See
`run_console.txt` for the console output of the run.
