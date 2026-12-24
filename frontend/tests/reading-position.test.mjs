import test from "node:test";
import assert from "node:assert/strict";
import {
  POSITION_KEEP_MS,
  POSITION_LIMIT,
  parsePositions,
  rememberPosition,
  resumeFraction,
  resumeLabel,
} from "../src/lib/reading-position.ts";

const NOW = 1_800_000_000_000;

test("parsePositions laat kapotte of vreemde waarden weg", () => {
  assert.deepEqual(parsePositions(null), {});
  assert.deepEqual(parsePositions("geen json"), {});
  assert.deepEqual(parsePositions("[1,2]"), {});
  assert.deepEqual(
    parsePositions(JSON.stringify({ a: { f: 0.4, t: NOW }, b: { f: 2, t: NOW }, c: "x", d: { f: 0.5 } })),
    { a: { f: 0.4, t: NOW } },
  );
});

test("rememberPosition bewaart het midden en vergeet begin en einde", () => {
  assert.deepEqual(rememberPosition({}, "a", 0.456, NOW), { a: { f: 0.456, t: NOW } });
  assert.deepEqual(rememberPosition({ a: { f: 0.5, t: NOW } }, "a", 0.05, NOW), {});
  assert.deepEqual(rememberPosition({ a: { f: 0.5, t: NOW } }, "a", 0.97, NOW), {});
  assert.deepEqual(rememberPosition({}, "a", Number.NaN, NOW), {});
});

test("rememberPosition ruimt oude en te veel posities op", () => {
  const old = { oud: { f: 0.5, t: NOW - POSITION_KEEP_MS - 1 } };
  assert.deepEqual(Object.keys(rememberPosition(old, "nieuw", 0.5, NOW)), ["nieuw"]);
  const many = Object.fromEntries(
    Array.from({ length: POSITION_LIMIT + 5 }, (_, i) => [`x${i}`, { f: 0.5, t: NOW - i * 1000 }]),
  );
  const kept = rememberPosition(many, "nieuw", 0.3, NOW + 1);
  assert.equal(Object.keys(kept).length, POSITION_LIMIT);
  assert.ok("nieuw" in kept && "x0" in kept && !(`x${POSITION_LIMIT + 4}` in kept));
});

test("resumeFraction en resumeLabel", () => {
  const positions = { a: { f: 0.45, t: NOW - 1000 }, oud: { f: 0.5, t: NOW - POSITION_KEEP_MS } };
  assert.equal(resumeFraction(positions, "a", NOW), 0.45);
  assert.equal(resumeFraction(positions, "oud", NOW), null);
  assert.equal(resumeFraction(positions, "onbekend", NOW), null);
  assert.equal(resumeLabel(0.454), "Verder lezen waar je was (45%)");
});
