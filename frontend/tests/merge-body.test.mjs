import test from "node:test";
import assert from "node:assert/strict";
import { mergeFetchedBody, shouldAutoMarkRead } from "../src/lib/reading.ts";

const opened = {
  id: "a1",
  read: false,
  saved: true,
  liveblog: false,
  image_url: null,
  author: null,
  body: { status: "summary", blocks: null },
};
const fetched = {
  ...opened,
  saved: false,
  liveblog: true,
  image_url: "/api/reading/articles/a1/images/cover",
  author: "Redactie Voorbeeld",
  body: { status: "full", blocks: [{ type: "time", text: "14:32" }, { type: "p", text: "Update." }] },
};

test("opgehaalde tekst die een liveblog blijkt, maakt het open artikel een liveblog", () => {
  const merged = mergeFetchedBody(opened, fetched);
  assert.equal(merged.liveblog, true);
  assert.deepEqual(merged.body, fetched.body);
  assert.equal(merged.author, "Redactie Voorbeeld");
  // De status van het open artikel blijft (bewaren kan intussen zijn gewijzigd).
  assert.equal(merged.saved, true);
  // En sluiten markeert het dan niet automatisch als gelezen.
  assert.equal(
    shouldAutoMarkRead({
      loaded: true, textAvailable: true, read: merged.read, reachedEnd: true, manualUnread: false,
      liveblog: merged.liveblog,
    }),
    false,
  );
});

test("een al herkend liveblog blijft liveblog, ook als de nieuwe tekst geen tijdblokken heeft", () => {
  const merged = mergeFetchedBody({ ...opened, liveblog: true }, { ...fetched, liveblog: false });
  assert.equal(merged.liveblog, true);
});

test("zonder open artikel geldt het opgehaalde resultaat", () => {
  assert.equal(mergeFetchedBody(null, fetched), fetched);
});
