// The evaluation dashboard (administrators only): the runs EvalBench has registered, one run
// in full, and two runs side by side. Everything on these screens is read from the result
// files by the service; see src/evalFigures.tsx for how a figure is drawn and why.
import { useState } from "react";
import type { EvalComparison, EvalRun, EvalRunLine, RetrievalBlock } from "../api/types";
import { useAuth } from "../auth";
import { FigureTable, FigureValue, KindBadge, LimitsBlock, showNumber } from "../evalFigures";
import { Link, navigate } from "../router";
import { Empty, ErrorNote, Loading, formatWhen, useLoad } from "../ui";

function RunState(props: { run: EvalRunLine }) {
  const { run } = props;
  return (
    <>
      {run.file !== "ok" && <span className="badge status-failed">{run.file_words}</span>}
      {!run.complete && <span className="badge status-queued">unfinished: {run.repeats ?? 0} repeat(s)</span>}
      {!run.is_result && <span className="badge status-failed">mock model: not a result</span>}
      {run.file === "ok" && run.complete && run.is_result && <span className="badge status-done">complete</span>}
    </>
  );
}

/** The settings that tell this run apart from the others of its tier, folded away until asked for. */
function Settings(props: { run: EvalRunLine }) {
  const pairs = Object.entries(props.run.settings_that_differ);
  if (pairs.length === 0) return <span className="muted">none</span>;
  return (
    <details>
      <summary>{pairs.length} setting(s)</summary>
      <ul className="plain small settings">
        {pairs.map(([key, value]) => (
          <li key={key}>
            <strong>{key}:</strong> {typeof value === "string" ? value : JSON.stringify(value)}
          </li>
        ))}
      </ul>
    </details>
  );
}

// ------------------------------------------------------------------ the list of runs

export function EvaluationScreen() {
  const { client } = useAuth();
  const runs = useLoad(() => client.evalRuns(), "eval-runs");
  // The runs ticked for a comparison, in the order they were ticked. Two at most.
  const [chosen, setChosen] = useState<string[]>([]);

  if (runs.state === "loading") return <Loading what="the evaluation runs" />;
  if (runs.state === "error") {
    return <ErrorNote error={runs.error} onRetry={runs.reload} what="The runs could not be loaded." />;
  }
  const data = runs.data;

  function toggle(runId: string) {
    setChosen((old) => (old.includes(runId) ? old.filter((id) => id !== runId) : [...old, runId].slice(-2)));
  }

  function compare() {
    // A = the run that started first: a comparison reads "what changed from A to B".
    const started = new Map(data.datasets.flatMap((d) => d.runs.map((r) => [r.run_id, r.started_at ?? ""])));
    const [a, b] = [...chosen].sort((x, y) => (started.get(x) ?? "").localeCompare(started.get(y) ?? ""));
    if (a && b) navigate(`/evaluation/compare?a=${a}&b=${b}`);
  }

  return (
    <>
      <h1>Evaluation</h1>
      <p className="muted">
        What EvalBench's result files say. This page works out nothing: a number here is a number in a
        result file, and where a file has no value the page shows the file's words.
      </p>
      {!data.configured || data.datasets.length === 0 ? (
        <Empty title={data.words} />
      ) : (
        <>
          <div className="row">
            <button type="button" className="primary" disabled={chosen.length !== 2} onClick={compare}>
              Compare the two chosen runs
            </button>
            <span className="muted" role="status">
              {chosen.length} of 2 chosen. {data.words}
            </span>
          </div>
          {data.datasets.map((dataset) => (
            <section key={`${dataset.name} ${dataset.version}`} className="card">
              <h2>
                {dataset.name} <span className="muted">version {dataset.version ?? "not recorded"}</span>
              </h2>
              <div className="scroll">
                <table className="figures">
                  <thead>
                    <tr>
                      <th scope="col">Compare</th>
                      <th scope="col">Run</th>
                      <th scope="col">Tier</th>
                      <th scope="col">System</th>
                      <th scope="col">Model</th>
                      <th scope="col">Started</th>
                      <th scope="col">State</th>
                      <th scope="col">Settings that differ from the other runs</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dataset.runs.map((run) => (
                      <tr key={run.run_id}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`Choose run ${run.run_id} for the comparison`}
                            checked={chosen.includes(run.run_id)}
                            disabled={run.file !== "ok"}
                            onChange={() => toggle(run.run_id)}
                          />
                        </td>
                        <th scope="row" className="run-id">
                          {run.file === "ok" ? (
                            <Link to={`/evaluation/runs/${run.run_id}`}>{run.run_id}</Link>
                          ) : (
                            run.run_id
                          )}
                        </th>
                        <td>{run.tier}</td>
                        <td>{run.adapter ?? "not recorded"}</td>
                        <td>{run.model}</td>
                        <td>{run.started_at ? formatWhen(run.started_at) : "not recorded"}</td>
                        <td>
                          <RunState run={run} />
                        </td>
                        <td>
                          <Settings run={run} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
        </>
      )}
      {data.not_listed.length > 0 && (
        <p className="warn">Not listed: {data.not_listed.join("; ")}</p>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------- one run

function RunFacts(props: { run: EvalRunLine }) {
  const { run } = props;
  return (
    <dl className="facts">
      <div>
        <dt>Dataset</dt>
        <dd>
          {run.dataset} {run.dataset_version}
        </dd>
      </div>
      <div>
        <dt>Tier</dt>
        <dd>{run.tier}</dd>
      </div>
      <div>
        <dt>System</dt>
        <dd>{run.adapter ?? "not recorded"}</dd>
      </div>
      <div>
        <dt>Model</dt>
        <dd>{run.model}</dd>
      </div>
      <div>
        <dt>Started</dt>
        <dd>{run.started_at ? formatWhen(run.started_at) : "not recorded"}</dd>
      </div>
      <div>
        <dt>Code</dt>
        <dd>
          {run.git_commit ? run.git_commit.slice(0, 7) : "not recorded"}
          {run.git_dirty && " (uncommitted changes)"}
        </dd>
      </div>
      <div>
        <dt>State</dt>
        <dd>
          <RunState run={run} />
        </dd>
      </div>
    </dl>
  );
}

function Retrieval(props: { block: RetrievalBlock; title: string; limits: EvalRun["expert"] }) {
  const { block } = props;
  const limits = props.limits?.limits ?? null;
  return (
    <section className={`card${block.provisional ? " provisional" : ""}`}>
      <h2>
        {props.title} {block.provisional && <span className="badge kind-provisional">PROVISIONAL</span>}
      </h2>
      <p>
        Status: <strong>{block.status}</strong>
        {block.reason && block.reason !== block.status && <> ({block.reason})</>}
      </p>
      {block.warning && <p className="warn">{block.warning}</p>}
      {block.questions_note && <p className="warn">{block.questions_note}</p>}
      {block.judge_calibration && <p className="warn">Judge: {block.judge_calibration}</p>}
      {block.pairs_judged && (
        <p>
          {block.pairs_judged.label}: <FigureValue figure={block.pairs_judged} limits={limits} />
        </p>
      )}
      {block.retrievers.length === 0 ? (
        <p className="muted">The result file lists no retriever here.</p>
      ) : (
        <table className="figures">
          <thead>
            <tr>
              <th scope="col">Retriever</th>
              <th scope="col">Mean pooled Recall@{block.k ?? "K"}</th>
              <th scope="col">Judged share of the top {block.k ?? "K"}</th>
              <th scope="col">Questions scored</th>
              <th scope="col">Not fully judged</th>
              <th scope="col">Measured against</th>
            </tr>
          </thead>
          <tbody>
            {block.retrievers.map((r) => (
              <tr key={r.name}>
                <th scope="row">
                  {r.name}
                  {r.method && <span className="muted small range">{r.method}</span>}
                </th>
                <td>
                  <FigureValue figure={r.recall} limits={limits} />
                </td>
                <td>
                  <FigureValue figure={r.judged_share} limits={limits} />
                </td>
                <td>
                  {r.scored ?? "not recorded"} of {r.questions ?? "not recorded"}
                </td>
                <td>{r.not_fully_judged ?? "not recorded"}</td>
                <td>
                  <KindBadge kind={r.recall.measured_against} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {block.definition && <p className="muted small">{block.definition}</p>}
    </section>
  );
}

export function RunBody(props: { run: EvalRun }) {
  const { run } = props;
  const expert = run.expert ?? null;
  const limits = expert?.limits ?? null;
  const judge = run.provisional?.judge ?? null;
  return (
    <>
      <RunFacts run={run.run} />
      {run.notes.map((note) => (
        <p key={note} className="muted small">
          Dataset note: {note}
        </p>
      ))}

      {expert && (
        <section className="card" aria-labelledby="expert-title">
          <h2 id="expert-title">
            Expert-labelled results: citation verification <KindBadge kind="expert" />
          </h2>
          <p>
            Status: <strong>{expert.status}</strong>. Items scored against an expert label in this run:{" "}
            {expert.labelled_items ?? "not recorded"}.
          </p>
          {expert.withheld && (
            <p className="warn" role="note">
              <strong>Expert figures are not shown.</strong> The result file holds an expert score, but not
              the controls and limits that must stand beside it. In the service's words: "{expert.withheld}".
            </p>
          )}
          {/* The limits come FIRST, so nobody reads the score before what it is worth. */}
          {limits && <LimitsBlock limits={limits} of="this run" />}
          <FigureTable figures={expert.figures} limits={limits} caption="Expert-labelled figures" />
        </section>
      )}

      {run.controls && (
        <section className="card">
          <h2>
            Controls: faults planted on purpose <KindBadge kind="by construction" />
          </h2>
          <p className="muted">{run.controls.measured_against}</p>
          <FigureTable figures={run.controls.figures} limits={limits} caption="Constructed controls" />
          {run.controls.planted_passed.length > 0 && (
            <p className="small">
              Planted faults the system let through ({run.controls.planted_passed.length}):{" "}
              {run.controls.planted_passed.join(", ")}
            </p>
          )}
        </section>
      )}

      {run.provisional && (
        <section className="card provisional">
          <h2>
            AI judgments <span className="badge kind-provisional">PROVISIONAL</span>
          </h2>
          <p className="warn">{run.provisional.warning}</p>
          {judge && (
            <>
              <h3>LLM judge</h3>
              <p>
                Status: <strong>{judge.status}</strong>
                {judge.reason && <> ({judge.reason})</>}. Calibration verdict:{" "}
                <strong>{judge.verdict ?? "none recorded"}</strong>
                {judge.kappa_min !== null && <> (kappa needed: {showNumber(judge.kappa_min)})</>}.
              </p>
              <FigureTable figures={judge.figures} limits={limits} caption="LLM judge figures" />
            </>
          )}
          <h3>Against AI-written labels</h3>
          <p>
            Status: <strong>{run.provisional.ai_labels_status}</strong>
          </p>
          <FigureTable figures={run.provisional.ai_labels} limits={limits} caption="Provisional AI figures" />
        </section>
      )}

      {run.retrieval?.expert && (
        <Retrieval block={run.retrieval.expert} title="Retrieval against expert grades" limits={expert} />
      )}
      {run.retrieval?.provisional && (
        <Retrieval block={run.retrieval.provisional} title="Retrieval against an AI judge's grades" limits={expert} />
      )}

      {run.recorded && (
        <section className="card">
          <h2>Recorded run: a model, repeated</h2>
          {run.recorded.warning && <p className="warn">{run.recorded.warning}</p>}
          <p>
            Questions run: {run.recorded.questions_run ?? "not recorded"} of{" "}
            {run.recorded.questions_in_dataset ?? "not recorded"}. Repeats asked for:{" "}
            {run.recorded.repeats_requested ?? "not recorded"}.
          </p>
          <h3>
            Answer quality <span className="badge kind-provisional">PROVISIONAL</span>
          </h3>
          {run.recorded.questions_note && <p className="warn">{run.recorded.questions_note}</p>}
          {run.recorded.matcher_note && <p className="warn">{run.recorded.matcher_note}</p>}
          <FigureTable figures={run.recorded.quality} limits={null} caption="Answer quality, provisional" />
          <h3>Time</h3>
          <FigureTable figures={run.recorded.latency} limits={null} caption="Time" />
          <h3>Tokens and claims</h3>
          <FigureTable figures={run.recorded.usage} limits={null} caption="Tokens and claims" />
          <h3>Cost</h3>
          {run.recorded.cost_note && <p className="warn">{run.recorded.cost_note}</p>}
          <FigureTable figures={run.recorded.cost} limits={null} caption="Cost" />
          <p className="muted small">Price table: {run.recorded.prices}</p>
        </section>
      )}
    </>
  );
}

export function EvaluationRunScreen(props: { runId: string }) {
  const { client } = useAuth();
  const run = useLoad(() => client.evalRun(props.runId), props.runId);
  return (
    <>
      <p>
        <Link to="/evaluation">All runs</Link>
      </p>
      <h1>Run {props.runId}</h1>
      {run.state === "loading" && <Loading what="the run" />}
      {run.state === "error" && <ErrorNote error={run.error} onRetry={run.reload} what="The run could not be shown." />}
      {run.state === "ready" && <RunBody run={run.data} />}
    </>
  );
}

// ------------------------------------------------------------------------ two runs

export function ComparisonBody(props: { comparison: EvalComparison }) {
  const { comparison } = props;
  const sides = [
    ["A", comparison.a],
    ["B", comparison.b],
  ] as const;
  return (
    <>
      <div className="two">
        {sides.map(([name, side]) => (
          <section key={name} className="card">
            <h2>
              Run {name}: <Link to={`/evaluation/runs/${side.run.run_id}`}>{side.run.run_id}</Link>
            </h2>
            <RunFacts run={side.run} />
            {side.expert_withheld && (
              <p className="warn">
                <strong>Expert figures of run {name} are withheld.</strong> In the service's words: "
                {side.expert_withheld}".
              </p>
            )}
            {side.limits && <LimitsBlock limits={side.limits} of={`run ${name}`} />}
          </section>
        ))}
      </div>

      {comparison.warnings.map((warning) => (
        <p key={warning} className="warn">
          {warning}
        </p>
      ))}

      <section className="card">
        <h2>What was different between the two runs</h2>
        {comparison.settings_that_differ.length === 0 ? (
          <p className="muted">Nothing: the same run twice, or two runs with the same description.</p>
        ) : (
          <table className="figures settings-table">
            <thead>
              <tr>
                <th scope="col">Setting</th>
                <th scope="col">A</th>
                <th scope="col">B</th>
              </tr>
            </thead>
            <tbody>
              {comparison.settings_that_differ.map((row) => (
                <tr key={row.what}>
                  <th scope="row">{row.what}</th>
                  <td className="small">{row.a === null || row.a === undefined ? "not set" : String(row.a)}</td>
                  <td className="small">{row.b === null || row.b === undefined ? "not set" : String(row.b)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="card">
        <h2>The figures, side by side</h2>
        <p className="muted">
          The difference and its reading are EvalBench's (<code>evalbench compare</code>), not this page's.
          Two numbers that differ are not yet two systems that differ: read the last column.
        </p>
        <div className="scroll">
          <table className="figures">
            <thead>
              <tr>
                <th scope="col">Figure</th>
                <th scope="col">Measured against</th>
                <th scope="col">A</th>
                <th scope="col">B</th>
                <th scope="col">B minus A</th>
                <th scope="col">Reading</th>
              </tr>
            </thead>
            <tbody>
              {comparison.rows.map((row) => (
                <tr key={row.key}>
                  <th scope="row">
                    {row.label}
                    {row.note && <span className="muted small range">{row.note}</span>}
                  </th>
                  <td>
                    <KindBadge kind={row.measured_against} />
                  </td>
                  <td>
                    {row.a ? (
                      <FigureValue figure={row.a} limits={comparison.a.limits ?? null} />
                    ) : (
                      <span className="words">this run has no such figure</span>
                    )}
                  </td>
                  <td>
                    {row.b ? (
                      <FigureValue figure={row.b} limits={comparison.b.limits ?? null} />
                    ) : (
                      <span className="words">this run has no such figure</span>
                    )}
                  </td>
                  <td>
                    {row.difference === null ? (
                      <span className="words">no difference to state</span>
                    ) : (
                      <span title={`as EvalBench gives it: ${row.difference}`}>
                        {row.difference > 0 ? "+" : ""}
                        {showNumber(row.difference)}
                      </span>
                    )}
                  </td>
                  <td>
                    <strong>{row.reading}</strong>
                    {row.basis && <span className="muted small range">{row.basis}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

export function EvaluationCompareScreen(props: { a: string; b: string }) {
  const { client } = useAuth();
  const comparison = useLoad(() => client.evalCompare(props.a, props.b), `${props.a} ${props.b}`);
  return (
    <>
      <p>
        <Link to="/evaluation">All runs</Link>
      </p>
      <h1>Two runs side by side</h1>
      {comparison.state === "loading" && <Loading what="the comparison" />}
      {comparison.state === "error" && (
        <ErrorNote error={comparison.error} onRetry={comparison.reload} what="The two runs could not be compared." />
      )}
      {comparison.state === "ready" && <ComparisonBody comparison={comparison.data} />}
    </>
  );
}
