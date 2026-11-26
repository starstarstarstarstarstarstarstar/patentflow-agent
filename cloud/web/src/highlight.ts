// Find a quote inside a passage so the page can mark it.
//
// This is for DISPLAY only. Whether the quote is really in the source was decided by the
// checker on the server (`found_in_source`); this function never overrules it. It can fail
// to find a quote the checker found (the checker forgives more than line breaks), and the
// evidence inspector then says so instead of marking nothing silently.

export interface Segment {
  text: string;
  marked: boolean;
}

export interface Highlighted {
  segments: Segment[];
  /** False: the quote could not be placed, and `segments` is the passage unmarked. */
  found: boolean;
}

function escapeForPattern(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function locate(passage: string, quote: string): [number, number] | null {
  const exact = passage.indexOf(quote);
  if (exact >= 0) return [exact, exact + quote.length];
  // A PDF breaks lines where the page did, so the same words can be parted by a line
  // break in the passage and by a space in the quote. Any run of white space matches any.
  const words = quote.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return null;
  const match = new RegExp(words.map(escapeForPattern).join("\\s+")).exec(passage);
  return match ? [match.index, match.index + match[0].length] : null;
}

export function highlightQuote(passage: string, quote: string): Highlighted {
  const place = quote.trim() === "" ? null : locate(passage, quote);
  if (place === null) {
    return { segments: [{ text: passage, marked: false }], found: false };
  }
  const [start, end] = place;
  const segments: Segment[] = [
    { text: passage.slice(0, start), marked: false },
    { text: passage.slice(start, end), marked: true },
    { text: passage.slice(end), marked: false },
  ];
  return { segments: segments.filter((s) => s.text !== ""), found: true };
}
