// How one figure of an evaluation run is put on the page.
//
// Three rules, the same three the service keeps (src/prooflayer_cloud/dashboard.py):
//
// 1. The page works out no number. It prints the value the service sent. The only thing
//    done to a number is to cut it to four decimal places FOR READING; the value as it
//    arrived is in the cell's tooltip and in its `data-exact` attribute.
// 2. A figure without a value is shown as the WORDS that came with it ("awaiting expert
//    labels"), never as 0, never as an empty cell.
// 3. A figure measured against the expert labels is printed only when the limits of those
//    labels are on the same screen. `FigureValue` checks that itself: handed an expert
//    figure and no limits, it prints words, not the number. The service already refuses to
//    send such a figure; this is the second lock, on the side that draws.
import type { Figure, Limits } from "./api/types";

export const NO_LIMITS = "not shown: the limits that belong beside this figure did not arrive";
export const NO_WORDS = "no value, and the service gave no reason";

/** A number for reading: whole numbers as they are, others cut to four decimal places. */
export function showNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
}

function unit(fmt: Figure["fmt"]): string {
  if (fmt === "seconds") return " s";
  if (fmt === "usd") return " USD";
  return "";
}

/** The words a figure is shown as when it may not, or cannot, be shown as a number. */
export function wordsInsteadOf(figure: Figure, limits: Limits | null): string | null {
  const value = figure.value ?? null;
  if (value === null) return figure.words?.trim() || NO_WORDS;
  if (figure.measured_against === "expert" && limits === null) return NO_LIMITS;
  return null;
}

export function FigureValue(props: { figure: Figure; limits: Limits | null }) {
  const { figure } = props;
  const words = wordsInsteadOf(figure, props.limits);
  if (words !== null) {
    // Words in a dashed box: told apart from a number by more than colour.
    return <span className="words">{words}</span>;
  }
  const value = figure.value as number;
  const of = figure.of ?? null;
  const hits = figure.hits ?? null;
  const low = figure.low ?? null;
  const high = figure.high ?? null;
  const values = figure.values ?? null;
  return (
    <span className="figure">
      <strong title={`as recorded: ${value}`} data-exact={value}>
        {showNumber(value)}
        {unit(figure.fmt)}
      </strong>
      {figure.fmt === "count" && of !== null && <> of {of}</>}
      {figure.fmt === "share" && hits !== null && of !== null && (
        <span className="muted">
          {" "}
          ({hits} of {of})
        </span>
      )}
      {figure.fmt !== "count" && figure.fmt !== "share" && of !== null && (
        <span className="muted"> ({of} items)</span>
      )}
      {low !== null && high !== null && (
        <span className="muted small range">
          {figure.range_is ?? "range"}: {showNumber(low)} to {showNumber(high)}
        </span>
      )}
      {values !== null && values.length > 0 && (
        <span className="muted small range">
          each repeat: {values.map((v) => (v === null ? "no value" : showNumber(v))).join(", ")}
        </span>
      )}
    </span>
  );
}

const KIND_WORDS: Record<Figure["measured_against"], string> = {
  expert: "expert labels",
  "by construction": "by construction",
  "provisional AI": "provisional AI",
  provisional: "provisional",
  measured: "measured",
};

/** What a figure was measured against. Always a word; the colour only repeats it. */
export function KindBadge(props: { kind: Figure["measured_against"] }) {
  const slug = props.kind.replace(/\s+/g, "-").toLowerCase();
  return <span className={`badge kind-${slug}`}>{KIND_WORDS[props.kind]}</span>;
}

export function FigureTable(props: { figures: Figure[]; limits: Limits | null; caption: string }) {
  if (props.figures.length === 0) return <p className="muted">The result file has no figure here.</p>;
  return (
    <table className="figures">
      <caption className="visually-hidden">{props.caption}</caption>
      <thead>
        <tr>
          <th scope="col">Figure</th>
          <th scope="col">Value</th>
          <th scope="col">Measured against</th>
        </tr>
      </thead>
      <tbody>
        {props.figures.map((figure) => (
          <tr key={figure.key}>
            <th scope="row">
              {figure.label}
              {figure.note && <span className="muted small range">{figure.note}</span>}
            </th>
            <td>
              <FigureValue figure={figure} limits={props.limits} />
            </td>
            <td>
              <KindBadge kind={figure.measured_against} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The block that must stand beside every expert figure. */
export function LimitsBlock(props: { limits: Limits; of: string }) {
  const { limits } = props;
  return (
    <div className="limits" role="note" aria-label={`Limits of the expert labels, ${props.of}`}>
      <h3>Read this beside the expert score ({props.of})</h3>
      <p>
        <strong>Limits.</strong> {limits.limits}
      </p>
      <FigureTable
        figures={[...limits.controls, ...limits.attention, limits.ai_led]}
        limits={limits}
        caption="Controls and labeller checks beside the expert score"
      />
      {limits.known_wrong_labels.length > 0 && (
        <p className="warn">
          {limits.known_wrong_labels.length} labels are known to be wrong and are still in the key
          the score uses: {limits.known_wrong_labels.join(", ")}
        </p>
      )}
      <p className="muted small">
        Source: {limits.source}, written {limits.written}.
      </p>
    </div>
  );
}
