import { describe, expect, it } from "vitest";
import { highlightQuote } from "./highlight";

const PASSAGE = "The pellets were dried at 120 C for 2 hours and then\ncalcined at 800 C for 4 hours in air.";

describe("highlightQuote", () => {
  it("marks a quote that is in the passage word for word", () => {
    const shown = highlightQuote(PASSAGE, "dried at 120 C");
    expect(shown.found).toBe(true);
    expect(shown.segments).toEqual([
      { text: "The pellets were ", marked: false },
      { text: "dried at 120 C", marked: true },
      { text: " for 2 hours and then\ncalcined at 800 C for 4 hours in air.", marked: false },
    ]);
  });

  it("never loses or changes a character of the passage", () => {
    for (const quote of ["dried at 120 C", "and then calcined", "not in there", ""]) {
      const joined = highlightQuote(PASSAGE, quote).segments.map((s) => s.text).join("");
      expect(joined).toBe(PASSAGE);
    }
  });

  it("finds a quote whose space is a line break in the passage", () => {
    const shown = highlightQuote(PASSAGE, "and then calcined at 800 C");
    expect(shown.found).toBe(true);
    expect(shown.segments.find((s) => s.marked)?.text).toBe("and then\ncalcined at 800 C");
  });

  it("says so when the quote is not in the passage, and marks nothing", () => {
    const shown = highlightQuote(PASSAGE, "calcined at 900 C");
    expect(shown.found).toBe(false);
    expect(shown.segments).toEqual([{ text: PASSAGE, marked: false }]);
  });

  it("treats the signs of a pattern in a quote as plain characters", () => {
    const shown = highlightQuote("yield (wt.%) was 5.0 [a] + b", "(wt.%) was 5.0 [a] + b");
    expect(shown.found).toBe(true);
    // "5x0" must not match "5.0": the dot is a dot.
    expect(highlightQuote("the value 5x0 here", "5.0").found).toBe(false);
  });

  it("marks nothing for an empty quote", () => {
    expect(highlightQuote(PASSAGE, "   ").found).toBe(false);
  });
});
