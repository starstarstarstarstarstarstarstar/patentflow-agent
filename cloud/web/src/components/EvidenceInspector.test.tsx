// The evidence inspector and the list of claims around it, rendered in a pretend browser
// (jsdom). The data has the shape the service sends (`/claims` and `/evidence`).
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Claim, Claims, Passage } from "../api/types";
import { AnswerBody } from "../screens/AnswerScreen";
import { EvidenceInspector } from "./EvidenceInspector";

afterEach(cleanup);

const TEXT = "The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours in air.";
const SPAN = { document_id: "user-1:abc", page_number: 3, char_start: 40, char_end: 76 };

const KEPT: Claim = {
  claim_id: "c1",
  statement: "The pellets were calcined at 800 C for 4 hours.",
  support: "supported",
  evidence: [{ chunk_id: "k1", document_id: "user-1:abc", quote: "calcined at 800 C for 4 hours in air", spans: [SPAN] }],
  checks: [
    { name: "quote_found", passed: true, detail: "the quote is in the passage" },
    { name: "numbers_supported", passed: true, detail: "" },
  ],
  warnings: [],
  verifier: "rules/4",
};

const DROPPED: Claim = {
  claim_id: "c2",
  statement: "The pellets were calcined at 900 C.",
  support: "unsupported",
  evidence: [{ chunk_id: "k1", document_id: "user-1:abc", quote: "calcined at 800 C for 4 hours in air", spans: [SPAN] }],
  checks: [
    { name: "quote_found", passed: true, detail: "" },
    { name: "numbers_supported", passed: false, detail: "900 is not in the quote" },
  ],
  warnings: ["a number in the statement has no source"],
  verifier: "rules/4",
};

const PASSAGE: Passage = {
  chunk_id: "k1",
  document_id: "d".repeat(32),
  title: "Calcination of nickel catalysts",
  shown_to_model: true,
  text: TEXT,
  heading_path: ["Methods"],
  spans: [{ document_id: "user-1:abc", page_number: 3, char_start: 0, char_end: 90 }],
  cited_by: ["c1", "c2"],
  quotes: [],
};

function open(claim: Claim, kept = true, passages: Passage[] = [PASSAGE]) {
  const onClose = vi.fn();
  render(<EvidenceInspector claim={claim} kept={kept} passages={passages} onClose={onClose} />);
  return onClose;
}

describe("the evidence inspector", () => {
  it("shows the passage with the quote marked, the page, the document and the checks", () => {
    open(KEPT);

    const marks = screen.getByTestId("passage-text").querySelectorAll("mark");
    expect(marks).toHaveLength(1);
    expect(marks[0]?.textContent).toBe("calcined at 800 C for 4 hours in air");
    // The whole passage is there around the mark, unchanged.
    expect(screen.getByTestId("passage-text").textContent).toBe(TEXT);

    expect(screen.getByText("Page 3")).toBeTruthy();
    const link = screen.getByRole("link", { name: "Calcination of nickel catalysts" });
    expect(link.getAttribute("href")).toBe(`/documents/${"d".repeat(32)}`);
    expect(screen.getByText("Supported")).toBeTruthy();
    expect(screen.getByText("All 2 checks passed.")).toBeTruthy();
    expect(screen.getByText("quote_found")).toBeTruthy();
    expect(screen.getByText(/Judged by rules\/4/)).toBeTruthy();
    expect(screen.queryByText(/NOT part of the answer/)).toBeNull();
  });

  it("says that a withheld claim is not part of the answer, and why", () => {
    open(DROPPED, false);

    expect(screen.getByText(/This claim is NOT part of the answer/)).toBeTruthy();
    expect(screen.getByText("Not supported")).toBeTruthy();
    expect(screen.getByText("Withheld")).toBeTruthy();
    expect(screen.getByText("1 of 2 checks failed.")).toBeTruthy();
    const failed = screen.getByText("numbers_supported").closest("li");
    expect(failed?.className).toBe("check-fail");
    expect(failed?.textContent).toContain("Failed");
    expect(failed?.textContent).toContain("900 is not in the quote");
    expect(screen.getByText("a number in the statement has no source")).toBeTruthy();
  });

  it("marks nothing and says so when the checker did not find the quote", () => {
    const invented: Claim = {
      ...DROPPED,
      evidence: [{ chunk_id: "k1", document_id: "user-1:abc", quote: "calcined at 900 C overnight", spans: [] }],
    };
    open(invented, false);

    expect(screen.getByText(/The checker did not find this quote in the passage it names/)).toBeTruthy();
    expect(screen.getByText("calcined at 900 C overnight")).toBeTruthy(); // what the model wrote
    expect(screen.getByTestId("passage-text").querySelectorAll("mark")).toHaveLength(0);
    // The page falls back to where the PASSAGE is, and says that it is the passage's page.
    expect(screen.getByText("Passage on page 3")).toBeTruthy();
  });

  it("does not mark a quote the checker refused, even if the words are in the passage", () => {
    // The verdict is the server's. If the checker says "not found" the page must not
    // paint a highlight that looks like support.
    const refused: Claim = { ...DROPPED, evidence: [{ ...DROPPED.evidence[0]!, spans: [] }] };
    open(refused, false);
    expect(screen.getByText(/The checker did not find this quote/)).toBeTruthy();
  });

  it("warns when the model cited a passage it was not shown", () => {
    open(KEPT, true, [{ ...PASSAGE, shown_to_model: false, text: null, spans: [] }]);
    expect(screen.getByText("The model cited a passage it was not shown.")).toBeTruthy();
    expect(screen.getByText("The text of this passage is not stored with the answer.")).toBeTruthy();
  });

  it("says so when a claim cites nothing", () => {
    open({ ...DROPPED, evidence: [] }, false);
    expect(screen.getByText("This claim cites no passage.")).toBeTruthy();
  });

  it("takes the keyboard when it opens and closes on Escape", () => {
    const onClose = open(KEPT);
    const heading = screen.getByRole("heading", { name: "Evidence" });
    expect(document.activeElement).toBe(heading);

    fireEvent.keyDown(heading, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("the claims of an answer", () => {
  const claims = (dropped: Claim[]): Claims => ({
    answer_id: "a".repeat(32),
    question: "At what temperature were the pellets calcined?",
    abstained: false,
    abstain_reason: null,
    abstain_detail: "",
    text: "",
    support: "supported",
    claims: [KEPT],
    dropped,
  });
  const evidence = { answer_id: "a".repeat(32), passages: [PASSAGE] };

  it("shows a withheld claim, marked as withheld, never hidden", () => {
    render(<AnswerBody claims={claims([DROPPED])} evidence={evidence} />);

    expect(screen.getByRole("heading", { name: "Claims in the answer (1)" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Withheld by the checker (1)" })).toBeTruthy();
    const withheld = screen.getByRole("button", { name: /The pellets were calcined at 900 C\./ });
    expect(withheld.className).toContain("withheld");
    expect(within(withheld).getByText("Withheld")).toBeTruthy();
    expect(within(withheld).getByText("Not supported")).toBeTruthy();
  });

  it("keeps the withheld section on the page when nothing was withheld", () => {
    render(<AnswerBody claims={claims([])} evidence={evidence} />);
    expect(screen.getByRole("heading", { name: "Withheld by the checker (0)" })).toBeTruthy();
    expect(screen.getByText("The model made no claim that the checker threw out.")).toBeTruthy();
  });

  it("opens the inspector on a click and gives the keyboard back on close", () => {
    render(<AnswerBody claims={claims([DROPPED])} evidence={evidence} />);
    expect(screen.queryByRole("heading", { name: "Evidence" })).toBeNull();

    const claim = screen.getByRole("button", { name: /calcined at 800 C for 4 hours\./ });
    fireEvent.click(claim);
    expect(claim.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Evidence" }));
    expect(screen.getByTestId("passage-text").querySelector("mark")?.textContent).toBe(
      "calcined at 800 C for 4 hours in air",
    );

    fireEvent.click(screen.getByRole("button", { name: /Close/ }));
    expect(screen.queryByRole("heading", { name: "Evidence" })).toBeNull();
    expect(document.activeElement).toBe(claim);
  });

  it("says that no answer was given when the model abstained", () => {
    const abstained: Claims = {
      ...claims([]),
      claims: [],
      abstained: true,
      abstain_reason: "not_answerable",
      abstain_detail: "The passages do not say this.",
    };
    render(<AnswerBody claims={abstained} evidence={{ ...evidence, passages: [] }} />);
    expect(screen.getByText("No answer was given.")).toBeTruthy();
    expect(screen.getByText(/The passages do not say this\./)).toBeTruthy();
  });
});
