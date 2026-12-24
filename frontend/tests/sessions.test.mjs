import test from "node:test";
import assert from "node:assert/strict";
import { otherSessions, sessionMethod, sessionName } from "../src/lib/sessions.ts";

test("sessionName gebruikt het apparaatlabel, anders een rustige terugval", () => {
  assert.equal(sessionName({ device: "Safari op iPhone", current: false }), "Safari op iPhone");
  assert.equal(sessionName({ device: null, current: true }), "Dit apparaat");
  assert.equal(sessionName({ device: null, current: false }), "Onbekend apparaat");
});

test("sessionMethod noemt Bonkbox Start of het wachtwoord, en niets voor oude sessies", () => {
  assert.equal(sessionMethod("start"), "via Bonkbox Start");
  assert.equal(sessionMethod("password"), "met wachtwoord");
  assert.equal(sessionMethod(null), "");
  assert.equal(sessionMethod("onbekend"), "");
});

test("otherSessions telt alleen de andere apparaten", () => {
  assert.equal(otherSessions([{ current: true }, { current: false }, { current: false }]), 2);
  assert.equal(otherSessions([{ current: true }]), 0);
  assert.equal(otherSessions([]), 0);
});
