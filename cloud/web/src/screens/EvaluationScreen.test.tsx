// The evaluation dashboard, rendered in a pretend browser (jsdom). The data has the shape the
// service sends (`/v1/admin/eval/...`); the numbers are made up for these tests.
//
// What is checked is the page's half of three rules: no expert figure without its limits,
// words where there is no value (never a zero), and the provisional sections marked.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { ApiClient } from "../api/client";
import type { EvalComparison, EvalRun, EvalRunLine, Figure, Limits } from "../api/types";
import { AuthProvider } from "../auth";
import { FigureValue, NO_LIMITS, showNumber } from "../evalFigures";
import { ComparisonBody, RunBody } from "./EvaluationScreen";

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

function figure(key: string, more: Partial<Figure>): Figure {
  return { key, label: `Label of ${key}`, measured_against: "measured", fmt: "share", ...more };
}

const ACCURACY = figure("support.expert.accuracy", {
  measured_against: "expert",
  value: 0.6527777777777778,
  low: 0.5376130375315409,
  high: 0.7524657706099733,
  range_is: "95% interval",
  hits: 47,
  of: 72,
});

const LIMITS: Limits = {
  limits: "One labeller, working fast: a pilot reading and not a validated accuracy.",
  source: "the label log",
  written: "2026-11-26",
  controls: [
    figure("limits.controls.planted_rejected", { measured_against: "by construction", fmt: "count", value: 18, of: 20 }),
  ],
  attention: [
    figure("limits.attention.read_only_first_pass", {
      measured_against: "by construction",
      fmt: "count",
      words: "undefined: nothing to measure",
    }),
  ],
  ai_led: figure("limits.ai_led", { fmt: "count", value: 16, of: 72 }),
  known_wrong_labels: ["con-E025"],
  not_counted: {},
};

const LINE: EvalRunLine = {
  run_id: "rep-20261126T124418Z-6ce484",
  tier: "reproducible",
  dataset: "patent-chem-v1",
  dataset_version: "0.1.0",
  adapter: "patentflow",
  model: "no model: the reproducible tier calls none",
  started_at: "2026-11-26T12:44:18+00:00",
  complete: true,
  repeats: null,
  is_result: true,
  git_commit: "e418bf57fa83f0d4816bb29fff7e63a4b56d99bd",
  git_dirty: false,
  file: "ok",
  file_words: "The result file is the one that was registered.",
  settings_that_differ: {},
};

function run(more: Partial<EvalRun>): EvalRun {
  return { run: LINE, config: {}, notes: [], expert: null, controls: null, provisional: null, retrieval: null, recorded: null, ...more };
}

describe("an expert figure and its limits", () => {
  it("prints the limits before the score, on the same screen", () => {
    render(<RunBody run={run({ expert: { status: "scored", labelled_items: 72, withheld: null, figures: [ACCURACY], limits: LIMITS } })} />);
    const limits = screen.getByRole("note", { name: /Limits of the expert labels/ });
    expect(limits.textContent).toContain("a pilot reading and not a validated accuracy");
    const score = screen.getByText("0.6528");
    expect(score.getAttribute("data-exact")).toBe("0.6527777777777778"); // the value as it arrived
    // DOCUMENT_POSITION_FOLLOWING: the score comes AFTER the limits in the page.
    expect(limits.compareDocumentPosition(score) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(limits).getByText(/1 labels are known to be wrong/)).toBeTruthy();
  });

  it("does not print an expert number that arrived without limits", () => {
    // The service refuses to send this. If it ever did, the page still would not draw it.
    render(<RunBody run={run({ expert: { status: "scored", labelled_items: 72, withheld: null, figures: [ACCURACY], limits: null } })} />);
    expect(screen.queryByText("0.6528")).toBeNull();
    expect(document.body.textContent).not.toContain("0.65");
    expect(screen.getByText(NO_LIMITS)).toBeTruthy();
  });

  it("says that a score is withheld, and why", () => {
    const withheld = figure("support.expert.accuracy", { measured_against: "expert", words: "not shown: nothing recorded to read beside it" });
    render(<RunBody run={run({ expert: { status: "scored", labelled_items: 72, withheld: "not shown: nothing recorded to read beside it", figures: [withheld], limits: null } })} />);
    expect(screen.getByText("Expert figures are not shown.")).toBeTruthy();
    expect(screen.getAllByText(/nothing recorded to read beside it/).length).toBeGreaterThanOrEqual(2);
  });

  it("holds each side of a comparison to its own limits", () => {
    const comparison: EvalComparison = {
      a: { run: LINE, retriever: null, limits: LIMITS, expert_withheld: null },
      b: { run: { ...LINE, run_id: "rep-20261126T124500Z-aaaaaa" }, retriever: null, limits: null, expert_withheld: null },
      warnings: [],
      settings_that_differ: [],
      rows: [
        {
          key: ACCURACY.key,
          label: ACCURACY.label,
          measured_against: "expert",
          a: ACCURACY,
          b: { ...ACCURACY, value: 0.9123 },
          note: null,
          difference: 0.2595,
          difference_interval: null,
          reading: "inside the noise",
          basis: "the two 95% intervals overlap",
        },
      ],
      how_read: [],
    };
    render(<ComparisonBody comparison={comparison} />);
    expect(screen.getByText("0.6528")).toBeTruthy(); // A has its limits on the screen
    expect(screen.queryByText("0.9123")).toBeNull(); // B has none: words
    expect(screen.getByText(NO_LIMITS)).toBeTruthy();
    expect(screen.getByText("inside the noise")).toBeTruthy();
  });
});

describe("a figure without a value", () => {
  it("is words, never a zero", () => {
    const awaiting = figure("retrieval.expert.vector_search", { measured_against: "expert", words: "awaiting expert labels" });
    const { container } = render(<FigureValue figure={awaiting} limits={null} />);
    expect(container.textContent).toBe("awaiting expert labels");
    expect(container.querySelector("strong")).toBeNull();
  });

  it("shows a real zero as a zero, with what it is out of", () => {
    const zero = figure("support.controls.fault.unit", { measured_against: "by construction", fmt: "count", value: 0, of: 13 });
    const { container } = render(<FigureValue figure={zero} limits={null} />);
    expect(container.textContent).toBe("0 of 13");
  });

  it("cuts a number for reading and changes nothing else", () => {
    expect(showNumber(18)).toBe("18");
    expect(showNumber(0.6527777777777778)).toBe("0.6528");
    expect(showNumber(76.99233333333333)).toBe("76.9923");
    expect(showNumber(0.1)).toBe("0.1");
  });

  it("shows each repeat of a recorded run beside the mean, and the cost in words", () => {
    const latency = figure("recorded.latency_s", { fmt: "seconds", value: 76.99233333333333, low: 76.613, high: 77.739, range_is: "lowest to highest repeat", repeats: 3, values: [77.739, 76.625, 76.613] });
    const computing = figure("recorded.computing_cost", { fmt: "usd", words: "not measured" });
    const charges = figure("recorded.api_charges_usd", { fmt: "usd", value: 0, label: "API charges (US dollars). This is not the total cost" });
    render(
      <RunBody
        run={run({
          recorded: { is_result: true, warning: null, complete: true, repeats_requested: 3, questions_run: 12, questions_in_dataset: 12, questions_note: "AI-written, unreviewed questions", matcher_note: null, cost_note: null, prices: "built-in empty table", quality: [], latency: [latency], usage: [], cost: [charges, computing] },
        })}
      />,
    );
    expect(screen.getByText(/each repeat: 77.739, 76.625, 76.613/)).toBeTruthy();
    expect(screen.getByText("not measured")).toBeTruthy();
    expect(screen.getByText(/This is not the total cost/)).toBeTruthy();
    expect(screen.getByText("AI-written, unreviewed questions")).toBeTruthy();
  });
});

describe("the provisional sections", () => {
  it("are marked PROVISIONAL in words", () => {
    render(
      <RunBody
        run={run({
          provisional: { provisional: true, warning: "Scored against AI-written labels, not expert judgments.", judge: null, ai_labels_status: "scored", ai_labels: [] },
          retrieval: {
            expert: { measured_against: "expert", provisional: false, status: "awaiting expert labels", reason: null, warning: null, questions_note: null, k: 10, definition: null, judge_calibration: null, pairs_judged: null, retrievers: [] },
            provisional: { measured_against: "provisional AI", provisional: true, status: "scored against provisional AI grades", reason: null, warning: "Never a headline result.", questions_note: null, k: 10, definition: null, judge_calibration: "Not calibrated, and it cannot be.", pairs_judged: null, retrievers: [] },
          },
        })}
      />,
    );
    expect(screen.getAllByText("PROVISIONAL").length).toBe(2); // AI judgments, and retrieval by the AI judge
    expect(screen.getByText("awaiting expert labels")).toBeTruthy();
    expect(screen.getByText(/Not calibrated, and it cannot be/)).toBeTruthy();
  });
});

// ------------------------------------------------------------- who sees the screen at all

function startAs(role: "user" | "admin") {
  const user = { user_id: "u".repeat(32), email: "ada@example.org", role, is_active: true, created_at: "2026-11-26T00:00:00Z" };
  const asked: string[] = [];
  const fetchIt = (async (input: RequestInfo | URL) => {
    const url = String(input);
    asked.push(url);
    if (url.endsWith("/v1/auth/refresh")) {
      return new Response(JSON.stringify({ access_token: "pla_x", token_type: "bearer", expires_in: 900, user }), { status: 200 });
    }
    if (url.endsWith("/v1/admin/eval/runs")) {
      return new Response(JSON.stringify({ configured: false, words: "No folder is configured.", datasets: [], not_listed: [] }), { status: 200 });
    }
    return new Response(JSON.stringify([]), { status: 200 });
  }) as typeof fetch;
  window.history.replaceState(null, "", "/evaluation");
  render(
    <AuthProvider client={new ApiClient({ fetch: fetchIt, lock: (work) => work() })}>
      <App />
    </AuthProvider>,
  );
  return asked;
}

describe("the evaluation screen in the app", () => {
  it("is not offered to, and not loaded for, an ordinary user", async () => {
    const asked = startAs("user");
    expect(await screen.findByText("The evaluation pages are for administrators.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Evaluation" })).toBeNull();
    expect(asked.filter((url) => url.includes("/admin/"))).toEqual([]);
  });

  it("is in the navigation for an admin, and shows the service's words when nothing is configured", async () => {
    startAs("admin");
    expect(await screen.findByText("No folder is configured.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Evaluation" })).toBeTruthy();
  });
});
