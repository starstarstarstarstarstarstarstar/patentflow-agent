// Look through the built bundle (dist/) for things that must never be in one.
//
//   pnpm run build && pnpm run check:bundle
//
// Everything in a web bundle can be read by whoever opens the page. This front end needs
// no secret at all (the person's own password is typed in, the token lives in memory), so
// the right number of secrets in the bundle is zero. This is a search for known shapes;
// it cannot prove that a secret of an unknown shape is absent.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const DIST = new URL("../dist", import.meta.url).pathname;
const SHAPES = [
  ["a database address", /postgres(ql)?(\+\w+)?:\/\/[^\s"'`]+/],
  ["a private key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["an API key (sk-...)", /\bsk-[A-Za-z0-9_-]{20,}/],
  ["a GitHub token", /\bgh[pousr]_[A-Za-z0-9]{30,}/],
  ["an AWS key id", /\bAKIA[0-9A-Z]{16}\b/],
  ["a service token of ours (pla_/plr_ + 20 characters)", /\bpl[ar]_[A-Za-z0-9_-]{20,}/],
  ["a Bearer token written out", /Bearer [A-Za-z0-9_-]{20,}/],
  ["browser storage (the token must stay in memory)", /\b(localStorage|sessionStorage)\b/],
  ["a home folder path", /\/home\/[a-z][\w-]*\//],
];

function files(folder) {
  return readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

let findings = 0;
let bytes = 0;
const all = files(DIST);
for (const path of all) {
  const text = readFileSync(path, "utf8");
  bytes += text.length;
  for (const [what, shape] of SHAPES) {
    const match = shape.exec(text);
    if (match) {
      findings += 1;
      console.log(`${path.slice(DIST.length + 1)}: ${what}: ${match[0].slice(0, 40)}`);
    }
  }
}
console.log(`checked ${all.length} files, ${bytes} characters; findings: ${findings}`);
process.exit(findings === 0 ? 0 : 1);
