// Cost and latency (administrators only): what the service recorded per user and day, and
// the latest requests, jobs and model calls.
//
// Three rules, the same three the service keeps (src/prooflayer_cloud/usage.py). The page
// must not undo them:
//
// 1. The page works out NO number. There is no sum, no totals row and no average here. A
//    number is only made easier to read (thousands separators, seconds cut to three
//    decimals); the value as it arrived stays in the cell's tooltip and `data-exact`.
// 2. The charges are WORDS written by the service, and they are printed exactly as sent.
//    "$0 in API charges" is never cut to "$0": local inference has no provider bill, but the
//    hardware and the electricity are not priced, so "$0" alone would say too much.
// 3. A value that is null is shown as a word ("none"), never as 0. "No request that day"
//    and "the requests took 0 seconds" are two different facts.
import { useState } from "react";
import type { Usage, UsageDay, UsageSpan } from "../api/types";
import { useAuth } from "../auth";
import { ErrorNote, Loading, useLoad } from "../ui";

export const NOTHING_RECORDED = "Nothing was recorded in this period.";
export const NOT_SIGNED_IN = "not signed in";
export const NONE = "none";
// The service sends no charges text for a row that is not a model call (a request, a job).
// "none" in a column called Charges would read as "no charges", which nobody measured.
export const NOT_A_MODEL_CALL = "not a model call";

// The periods offered. The service takes any number from 1 to 90; four are enough to pick
// from. The words are written out, not built from the number, so the page counts nothing.
const PERIODS = [
  [1, "1 day"],
  [7, "7 days"],
  [30, "30 days"],
  [90, "90 days"],
] as const;
const DEFAULT_PERIOD = 7;

// Readable titles for the service's explanations. A key that is not listed here is shown
// under its own name, so an explanation the service adds later is not silently dropped.
const DEFINITION_TITLES: Record<string, string> = {
  gpu_seconds: "GPU seconds (measured)",
  charges: "Charges",
  latency: "p50 and p95",
};

/** A whole number for reading: 12345 becomes 12,345. Nothing is added up. */
export function showCount(value: number): string {
  // The locale is fixed so the page reads the same on every machine (and in the tests).
  return value.toLocaleString("en-US");
}

/** Seconds for reading: three decimals, thousands separators. */
export function showSeconds(value: number): string {
  // A time that is real but shorter than half a millisecond would print as "0.000", which
  // reads as "it took no time". Say that it is small instead.
  if (value > 0 && value < 0.0005) return "under 0.001";
  return value.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

/** A moment in UTC, because the first table groups by the UTC day. */
export function showUtc(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  return when.toISOString().slice(0, 19).replace("T", " ");
}

/** One number in a cell, or the word "none" when the service sent null. */
function Value(props: { value: number | null; show: (value: number) => string }) {
  if (props.value === null) return <span className="muted">{NONE}</span>;
  return (
    <span title={`as sent: ${props.value}`} data-exact={props.value}>
      {props.show(props.value)}
    </span>
  );
}

function Who(props: { email: string | null }) {
  return props.email === null ? <span className="muted">{NOT_SIGNED_IN}</span> : <>{props.email}</>;
}

function DayRow(props: { day: UsageDay }) {
  const { day } = props;
  return (
    <tr>
      <th scope="row" className="run-id">
        {day.day}
      </th>
      <td className="breakable who">
        <Who email={day.email} />
      </td>
      <td>
        <Value value={day.requests} show={showCount} />
      </td>
      <td>
        <Value value={day.request_p50_s} show={showSeconds} />
      </td>
      <td>
        <Value value={day.request_p95_s} show={showSeconds} />
      </td>
      <td>
        <Value value={day.jobs} show={showCount} />
      </td>
      <td>
        <Value value={day.job_p50_s} show={showSeconds} />
      </td>
      <td>
        <Value value={day.job_p95_s} show={showSeconds} />
      </td>
      <td>
        <Value value={day.model_calls} show={showCount} />
      </td>
      <td>
        <Value value={day.tokens_in} show={showCount} />
      </td>
      <td>
        <Value value={day.tokens_out} show={showCount} />
      </td>
      <td>
        <Value value={day.retries} show={showCount} />
      </td>
      <td>
        <Value value={day.gpu_seconds} show={showSeconds} />
      </td>
      {/* The service's words, whole. `api_charges_usd` is in the answer too and is NOT
          printed: a bare number in this column is what rule 2 forbids. */}
      <td>{day.charges}</td>
    </tr>
  );
}

function SpanRow(props: { span: UsageSpan }) {
  const { span } = props;
  return (
    <tr>
      <td className="run-id">{showUtc(span.started_at)}</td>
      <td>{span.kind}</td>
      <td className="breakable name">{span.name}</td>
      <td>{span.status}</td>
      <td className="breakable who">
        <Who email={span.email} />
      </td>
      <td>
        <Value value={span.seconds} show={showSeconds} />
      </td>
      <td className="breakable">{span.model ?? <span className="muted">{NONE}</span>}</td>
      <td>
        <Value value={span.tokens_in} show={showCount} />
      </td>
      <td>
        <Value value={span.tokens_out} show={showCount} />
      </td>
      <td>
        <Value value={span.retries} show={showCount} />
      </td>
      <td>{span.charges ?? <span className="muted">{NOT_A_MODEL_CALL}</span>}</td>
      {/* The whole id on one line: it is copied into a search of the traces and the logs. */}
      <td className="run-id">
        <code>{span.trace_id}</code>
      </td>
    </tr>
  );
}

/** Everything under the heading and the period control. Exported so a test can draw it alone. */
export function UsageBody(props: { usage: Usage }) {
  const { usage } = props;
  return (
    <>
      <p>
        Price file version: <strong>{usage.prices_version}</strong>. Days asked for: {usage.days}, counted
        from {showUtc(usage.since)} UTC.
      </p>
      {/* The service's own explanations, word for word. */}
      <dl className="definitions">
        {Object.entries(usage.definitions).map(([key, words]) => (
          <div key={key}>
            <dt>{DEFINITION_TITLES[key] ?? key}</dt>
            <dd>{words}</dd>
          </div>
        ))}
      </dl>

      <section className="card" aria-labelledby="usage-by-day-title">
        <h2 id="usage-by-day-title">Per user and day (UTC)</h2>
        {usage.by_day.length === 0 ? (
          <p className="muted">{NOTHING_RECORDED}</p>
        ) : (
          <div className="scroll">
            <table className="figures dense" id="usage-by-day" aria-labelledby="usage-by-day-title">
              <thead>
                <tr>
                  <th scope="col">Day</th>
                  <th scope="col">User</th>
                  <th scope="col">Requests</th>
                  <th scope="col">Request p50 (s)</th>
                  <th scope="col">Request p95 (s)</th>
                  <th scope="col">Jobs</th>
                  <th scope="col">Job p50 (s)</th>
                  <th scope="col">Job p95 (s)</th>
                  <th scope="col">Model calls</th>
                  <th scope="col">Tokens in</th>
                  <th scope="col">Tokens out</th>
                  <th scope="col">Retries</th>
                  <th scope="col">GPU seconds (measured)</th>
                  <th scope="col">Charges</th>
                </tr>
              </thead>
              <tbody>
                {usage.by_day.map((day) => (
                  <DayRow key={`${day.day} ${day.user_id ?? "nobody"}`} day={day} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* The service picks these rows by time alone (the newest first), not by the period
          above. So this table can have rows while the first has none, and it is hidden only
          when it is empty itself. */}
      {usage.recent.length > 0 && (
        <section className="card" aria-labelledby="usage-recent-title">
          <h2 id="usage-recent-title">Latest requests, jobs and model calls</h2>
          <p className="muted small">
            The newest rows the service sent, whatever period is chosen above. One row is one request,
            one try of a job, or one model call.
          </p>
          <div className="scroll">
            <table className="figures dense" id="usage-recent" aria-labelledby="usage-recent-title">
              <thead>
                <tr>
                  <th scope="col">Time (UTC)</th>
                  <th scope="col">Kind</th>
                  <th scope="col">Name</th>
                  <th scope="col">Status</th>
                  <th scope="col">User</th>
                  <th scope="col">Seconds</th>
                  <th scope="col">Model</th>
                  <th scope="col">Tokens in</th>
                  <th scope="col">Tokens out</th>
                  <th scope="col">Retries</th>
                  <th scope="col">Charges</th>
                  <th scope="col">Trace id</th>
                </tr>
              </thead>
              <tbody>
                {usage.recent.map((span, index) => (
                  // The answer has no id of the row itself, and one trace has many rows, so
                  // the place in the list is part of the key.
                  <SpanRow key={`${span.trace_id} ${index}`} span={span} />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}

export function UsageScreen() {
  const { client } = useAuth();
  const [days, setDays] = useState<number>(DEFAULT_PERIOD);
  // The key changes with the period, so choosing another one loads again.
  const usage = useLoad(() => client.usage(days), `usage ${days}`);
  return (
    <>
      <h1>Cost and latency</h1>
      <p className="muted">
        What the service recorded. This page works out nothing: no sum, no total, no average. A number
        here is a number the service sent, and where it sent none the page says "{NONE}".
      </p>
      {/* Outside the loading state on purpose: the control stays put while a new period loads. */}
      <p className="row">
        <label htmlFor="usage-days">Days in the first table (the last one is today, UTC)</label>
        <select id="usage-days" value={days} onChange={(event) => setDays(Number(event.target.value))}>
          {PERIODS.map(([n, words]) => (
            <option key={n} value={n}>
              {words}
            </option>
          ))}
        </select>
      </p>
      {usage.state === "loading" && <Loading what="what was recorded" />}
      {usage.state === "error" && (
        <ErrorNote error={usage.error} onRetry={usage.reload} what="The records could not be loaded." />
      )}
      {usage.state === "ready" && <UsageBody usage={usage.data} />}
    </>
  );
}
