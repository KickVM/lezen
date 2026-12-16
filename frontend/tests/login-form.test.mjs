import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("het inlogveld accepteert een korte gebruikersnaam", () => {
  const form = readFileSync(new URL("../src/components/login-form.tsx", import.meta.url), "utf8");
  const identifier = form.match(/<input\b[^>]*\bname="email"[^>]*>/)?.[0];

  assert.ok(identifier);
  assert.doesNotMatch(form, /\btype="email"/);
  assert.match(identifier, /\btype="text"/);
  assert.match(identifier, /\bautoComplete="username"/);
});
