import test from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "../src/lib/api.ts";
import { logoutConfirmed } from "../src/lib/session.ts";

test("uitloggen staat vast na bevestiging of als de sessie al weg is", () => {
  assert.equal(logoutConfirmed(null), true);
  assert.equal(logoutConfirmed(new ApiError("Log eerst in.", 401)), true);
});

test("bij een storing, geweigerde herkomst of netwerkfout is uitloggen niet bevestigd", () => {
  assert.equal(logoutConfirmed(new ApiError("Geen verbinding", 0)), false);
  assert.equal(logoutConfirmed(new ApiError("Storing", 503)), false);
  assert.equal(logoutConfirmed(new ApiError("Ongeldige herkomst", 403)), false);
  assert.equal(logoutConfirmed(new Error("onverwacht")), false);
});
