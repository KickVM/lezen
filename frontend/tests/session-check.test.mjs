import test from "node:test";
import assert from "node:assert/strict";
import { SESSION_COOKIE, classifySession, sessionCookieHeader } from "../src/lib/session-check.ts";

const user = { id: "u1", email: "lezer@voorbeeld.nl", name: "Lezer" };

test("alleen een geldige gebruiker telt als ingelogd", () => {
  assert.deepEqual(classifySession(200, user), { kind: "user", user });
  assert.deepEqual(classifySession(200, { id: "" }), { kind: "unavailable" });
  assert.deepEqual(classifySession(200, null), { kind: "unavailable" });
});

test("401 en 403 sturen naar Inloggen, een storing niet", () => {
  assert.deepEqual(classifySession(401, null), { kind: "anonymous" });
  assert.deepEqual(classifySession(403, null), { kind: "anonymous" });
  for (const status of [500, 502, 503, 504, 404, 429, null]) {
    assert.deepEqual(classifySession(status, null), { kind: "unavailable" }, String(status));
  }
});

test("alleen de sessiecookie gaat naar de backend", () => {
  assert.equal(SESSION_COOKIE, "lezen_session");
  assert.equal(sessionCookieHeader("abc"), "lezen_session=abc");
  assert.equal(sessionCookieHeader(undefined), null);
  assert.equal(sessionCookieHeader(""), null);
});
