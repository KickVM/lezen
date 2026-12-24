import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import {
  READER_SHORTCUT_HELP,
  SHORTCUT_HELP,
  isTypingTarget,
  moveIndex,
  readerCommand,
  shortcutCommand,
} from "../src/lib/shortcuts.ts";

const key = (value, extra = {}) => ({ key: value, ...extra });

test("letters en cijfers worden opdrachten in de lijst", () => {
  assert.deepEqual(shortcutCommand(key("j")), { type: "next" });
  assert.deepEqual(shortcutCommand(key("k")), { type: "previous" });
  assert.deepEqual(shortcutCommand(key("o")), { type: "open" });
  assert.deepEqual(shortcutCommand(key("s")), { type: "save" });
  assert.deepEqual(shortcutCommand(key("m")), { type: "read" });
  assert.deepEqual(shortcutCommand(key("/")), { type: "search" });
  assert.deepEqual(shortcutCommand(key("r")), { type: "refresh" });
  assert.deepEqual(shortcutCommand(key("?", { shiftKey: true })), { type: "help" });
  assert.deepEqual(shortcutCommand(key("1")), { type: "view", view: "foryou" });
  assert.deepEqual(shortcutCommand(key("5")), { type: "view", view: "saved" });
  assert.deepEqual(shortcutCommand(key("7")), { type: "view", view: "teletext" });
  assert.equal(shortcutCommand(key("8")), null);
  assert.equal(shortcutCommand(key("0")), null);
  assert.equal(shortcutCommand(key("J")), null);
  assert.equal(shortcutCommand(key("Enter")), null);
});

test("browsersneltoetsen, typen en al afgehandelde toetsen blijven ongemoeid", () => {
  for (const modifier of ["ctrlKey", "metaKey", "altKey"]) {
    assert.equal(shortcutCommand(key("r", { [modifier]: true })), null, modifier);
  }
  assert.equal(shortcutCommand(key("s", { defaultPrevented: true })), null);
  assert.equal(shortcutCommand(key("s", { isComposing: true })), null);
  assert.equal(shortcutCommand(key("j"), { tagName: "INPUT", type: "search" }), null);
  assert.equal(shortcutCommand(key("j"), { tagName: "TEXTAREA" }), null);
  assert.equal(shortcutCommand(key("j"), { tagName: "SELECT" }), null);
  assert.equal(shortcutCommand(key("j"), { tagName: "DIV", isContentEditable: true }), null);
  // Een knop of vinkje is geen tekstveld.
  assert.deepEqual(shortcutCommand(key("j"), { tagName: "BUTTON" }), { type: "next" });
  assert.equal(isTypingTarget({ tagName: "INPUT", type: "checkbox" }), false);
  assert.equal(isTypingTarget({ tagName: "INPUT" }), true);
  assert.equal(isTypingTarget(null), false);
});

test("door de lijst bewegen stopt aan de randen", () => {
  assert.equal(moveIndex(-1, 5, 1), 0);
  assert.equal(moveIndex(-1, 5, -1), 4);
  assert.equal(moveIndex(0, 5, -1), 0);
  assert.equal(moveIndex(4, 5, 1), 4);
  assert.equal(moveIndex(2, 5, 1), 3);
  assert.equal(moveIndex(9, 5, 1), 0);
  assert.equal(moveIndex(0, 0, 1), -1);
});

test("de hulp noemt elke toets en de leeswerkruimte zet de toetsen uit in Teletekst", async () => {
  const keys = SHORTCUT_HELP.flatMap((entry) => entry.keys);
  for (const value of ["j", "k", "o", "s", "m", "/", "r", "?", "1", "7", "Esc"]) assert.ok(keys.includes(value), value);
  const workspace = await readFile(new URL("../src/components/reading-workspace.tsx", import.meta.url), "utf8");
  assert.match(workspace, /shortcutsActive = view !== "teletext" && readerId === null && !helpOpen/);
  assert.match(workspace, /document\.querySelector\("dialog\[open\]"\)/);
});

test("in de lezer: n volgende verhaal, s Later lezen, m Gelezen", () => {
  assert.deepEqual(readerCommand(key("n")), { type: "next" });
  assert.deepEqual(readerCommand(key("s")), { type: "save" });
  assert.deepEqual(readerCommand(key("m")), { type: "read" });
  assert.equal(readerCommand(key("j")), null);
  assert.equal(readerCommand(key("n", { metaKey: true })), null);
  assert.equal(readerCommand(key("n", { defaultPrevented: true })), null);
  assert.equal(readerCommand(key("s"), { tagName: "INPUT", type: "text" }), null);
  assert.deepEqual(READER_SHORTCUT_HELP.map(({ keys }) => keys.join("")), ["n", "s", "m"]);
});
