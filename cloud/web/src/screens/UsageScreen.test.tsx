// The cost and latency page, rendered in a pretend browser (jsdom). The data has the shape the
// service sends (`GET /v1/admin/usage`); the numbers are made up for these tests.
//
// What is checked is the page's half of three rules: the charges are the service's words and
// never a bare "$0", a value that is null is the word "none" and never a zero, and the page
// adds no number of its own.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { ApiClient } from "../api/client";
import type { Usage, UsageDay, UsageSpan } from "../api/types";
import { AuthProvider } from "../auth";
import { NOTHING_RECORDED, UsageBody, showCount, showSeconds, showUtc } from "./UsageScreen";

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

const ZERO_API = "$0 in API charges";
const UNKNOWN = "unknown: 2 of 2 model call(s) went to a model with no price in the price file";

function day(more: Partial<UsageDay>): UsageDay {
  return {
    day: "2026-11-26",
    user_id: "a".repeat(32),
    email: "ada@example.org",
    requests: 41,
    request_p50_s: 0.0123456,
    request_p95_s: 0.25,
    jobs: 3,
    job_p50_s: 11.75,
    job_p95_s: 17.0001,
    model_calls: 7,
    tokens_in: 107395,
    tokens_out: 2311,
    retries: 1,
    gpu_seconds: 263.4567,
    local_cpu_seconds: 0,
    api_charges_usd: "0",
    charges: ZERO_API,
    ...more,
  };
}

function span(more: Partial<UsageSpan>): UsageSpan {
  return {
    started_at: "2026-11-26T12:44:18.250000+00:00",
    kind: "llm_call",
    name: "chat qwen/qwen3.5-9b",
    status: "ok",
    user_id: "a".repeat(32),
    email: "ada@example.org",
    seconds: 3.700123,
    trace_id: "0123456789abcdef0123456789abcdef",
    job_id: null,
    model: "qwen/qwen3.5-9b",
    tokens_in: 26754,
    tokens_out: 512,
    retries: 0,
    model_seconds: 3.7,
    charges: ZERO_API,
    ...more,
  };
}

function usage(more: Partial<Usage>): Usage {
  return {
    days: 7,
    since: "2026-11-20T00:00:00+00:00",
    prices_version: "2026-11-26-test",
    definitions: {
      gpu_seconds: "Seconds inside HTTP requests to the local model server, measured with a wall clock.",
      charges: "What a model provider would bill for the tokens. This is not the total cost.",
      latency: "p50 is the middle value. p95: 95 in 100 were faster.",
    },
    by_day: [],
    recent: [],
    ...more,
  };
}

/** The text of every cell of a table, row by row, as a reader would see it. */
function cells(table: HTMLElement): string[][] {
  return within(table)
    .getAllByRole("row")
    .slice(1) // the header row
    .map((row) => [...row.children].map((cell) => (cell.textContent ?? "").trim()));
}

const byDay = () => screen.getByRole("table", { name: "Per user and day (UTC)" });
const latest = () => screen.getByRole("table", { name: "Latest requests, jobs and model calls" });

describe("the charges", () => {
  it("are the service's words for a day with only local calls, beside the measured GPU seconds", () => {
    render(<UsageBody usage={usage({ by_day: [day({})], recent: [span({})] })} />);
    expect(within(byDay()).getByRole("columnheader", { name: "GPU seconds (measured)" })).toBeTruthy();
    const [row] = cells(byDay());
    expect(row?.at(-1)).toBe(ZERO_API); // the charges, whole
    expect(row?.at(-2)).toBe("263.457"); // the GPU seconds, cut to three decimals for reading
    const gpu = within(byDay()).getByText("263.457");
    expect(gpu.getAttribute("data-exact")).toBe("263.4567"); // the value as it arrived

    // No cell anywhere is a bare "$0" (or "$0.00"): that would read as "it cost nothing".
    const every = [...cells(byDay()), ...cells(latest())].flat();
    expect(every.filter((text) => /^\$\s*0(\.0+)?$/.test(text))).toEqual([]);
    // Every dollar sign on the page is inside the service's own sentence.
    const dollars = (document.body.textContent ?? "").split("$").length - 1;
    const inWords = (document.body.textContent ?? "").split(ZERO_API).length - 1;
    expect(dollars).toBe(inWords);
    // The service's explanation may say "not the total cost"; no CELL may say "free" or "total".
    expect(every.filter((text) => /\bfree\b|\btotal\b/i.test(text))).toEqual([]);
  });

  it("stay 'unknown' when a model has no price: the page makes no dollar figure", () => {
    // `api_charges_usd` is null here. A page that printed it "as a number" would print $0.
    const unpriced = day({ api_charges_usd: null, charges: UNKNOWN });
    render(<UsageBody usage={usage({ definitions: {}, by_day: [unpriced], recent: [span({ charges: UNKNOWN })] })} />);
    expect(cells(byDay())[0]?.at(-1)).toBe(UNKNOWN);
    expect(cells(latest())[0]?.at(-2)).toBe(UNKNOWN);
    expect(document.body.textContent).not.toContain("$");
  });

  it("says a request or a job is not a model call, in words", () => {
    const request = span({ kind: "request", name: "GET /v1/documents", model: null, tokens_in: null, tokens_out: null, retries: null, model_seconds: null, charges: null });
    render(<UsageBody usage={usage({ by_day: [day({})], recent: [request] })} />);
    const [row] = cells(latest());
    // Time, kind, name, status, user, seconds, model, tokens in, tokens out, retries, charges, trace id.
    expect(row).toEqual([
      "2026-11-26 12:44:18",
      "request",
      "GET /v1/documents",
      "ok",
      "ada@example.org",
      "3.700",
      "none",
      "none",
      "none",
      "none",
      "not a model call",
      "0123456789abcdef0123456789abcdef",
    ]);
  });
});

describe("a value that is null", () => {
  it("is the word 'none', not 0", () => {
    // A user who only ran jobs that day: there is no request, so there is no request time.
    const jobsOnly = day({ requests: 0, request_p50_s: null, request_p95_s: null });
    render(<UsageBody usage={usage({ by_day: [jobsOnly] })} />);
    const [row] = cells(byDay());
    // Day, user, requests, request p50, request p95, jobs, job p50, job p95, ...
    expect(row?.slice(0, 8)).toEqual(["2026-11-26", "ada@example.org", "0", "none", "none", "3", "11.750", "17.000"]);
    // The real zero (0 requests) is a zero; the missing times are not.
    expect(row?.filter((text) => text === "0.000")).toEqual([]);
  });

  it("is 'not signed in' for an email, in both tables", () => {
    const nobody = { user_id: null, email: null };
    render(<UsageBody usage={usage({ by_day: [day(nobody)], recent: [span(nobody)] })} />);
    expect(cells(byDay())[0]?.[1]).toBe("not signed in");
    expect(cells(latest())[0]?.[4]).toBe("not signed in");
  });
});

describe("what the page does to a number", () => {
  it("only makes it readable", () => {
    expect(showCount(107395)).toBe("107,395");
    expect(showCount(0)).toBe("0");
    expect(showSeconds(1234.5)).toBe("1,234.500");
    expect(showSeconds(0)).toBe("0.000"); // a real zero stays a zero
    expect(showSeconds(0.0002)).toBe("under 0.001"); // a real, tiny time does not become one
    expect(showUtc("2026-11-26T23:59:58.900000+00:00")).toBe("2026-11-26 23:59:58");
    expect(showUtc("not a time")).toBe("not a time");
  });

  it("adds no row of its own: as many rows as the service sent, no total", () => {
    const two = [day({}), day({ user_id: "b".repeat(32), email: "bo@example.org", tokens_in: 5 })];
    render(<UsageBody usage={usage({ by_day: two, recent: [span({}), span({})] })} />);
    expect(cells(byDay()).length).toBe(2);
    expect(cells(latest()).length).toBe(2);
    for (const table of [byDay(), latest()]) expect(table.textContent).not.toMatch(/\b(total|sum|average|mean)\b/i);
    expect(screen.queryByText("107,400")).toBeNull(); // 107,395 + 5: nobody added them
  });

  it("prints the service's explanations word for word, and the price file's version", () => {
    const data = usage({ by_day: [day({})] });
    render(<UsageBody usage={data} />);
    for (const words of Object.values(data.definitions)) expect(screen.getByText(words)).toBeTruthy();
    expect(screen.getByText("2026-11-26-test")).toBeTruthy();
  });
});

describe("a period with nothing in it", () => {
  it("says so in words and draws no table", () => {
    render(<UsageBody usage={usage({})} />);
    expect(screen.getByText(NOTHING_RECORDED)).toBeTruthy();
    expect(NOTHING_RECORDED).toBe("Nothing was recorded in this period.");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Latest requests, jobs and model calls" })).toBeNull();
  });

  it("still shows the latest rows: the service does not pick those by the period", () => {
    render(<UsageBody usage={usage({ recent: [span({})] })} />);
    expect(screen.getByText(NOTHING_RECORDED)).toBeTruthy();
    expect(screen.queryByRole("table", { name: "Per user and day (UTC)" })).toBeNull();
    expect(cells(latest()).length).toBe(1);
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
    if (url.includes("/v1/admin/usage")) {
      // Thirty days have a row; the default period has none.
      const body = usage(url.includes("days=30") ? { days: 30, by_day: [day({})] } : {});
      return new Response(JSON.stringify(body), { status: 200 });
    }
    return new Response(JSON.stringify([]), { status: 200 });
  }) as typeof fetch;
  window.history.replaceState(null, "", "/usage");
  render(
    <AuthProvider client={new ApiClient({ fetch: fetchIt, lock: (work) => work() })}>
      <App />
    </AuthProvider>,
  );
  return asked;
}

describe("the cost and latency page in the app", () => {
  it("is not offered to, and not loaded for, an ordinary user", async () => {
    const asked = startAs("user");
    expect(await screen.findByText("The cost and latency page is for administrators.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Cost and latency" })).toBeNull();
    expect(asked.filter((url) => url.includes("/admin/"))).toEqual([]);
  });

  it("is in the navigation for an admin, and loads again when another period is chosen", async () => {
    const asked = startAs("admin");
    expect(await screen.findByText(NOTHING_RECORDED)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Cost and latency", level: 1 })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Cost and latency" })).toBeTruthy();
    expect(asked.filter((url) => url.includes("/admin/"))).toEqual(["/v1/admin/usage?days=7"]);

    const periods = screen.getByLabelText(/Days in the first table/) as HTMLSelectElement;
    expect([...periods.options].map((option) => option.value)).toEqual(["1", "7", "30", "90"]);
    fireEvent.change(periods, { target: { value: "30" } });
    expect(await screen.findByRole("table", { name: "Per user and day (UTC)" })).toBeTruthy();
    await waitFor(() => expect(asked.at(-1)).toBe("/v1/admin/usage?days=30"));
  });
});
