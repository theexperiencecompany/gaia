import assert from "node:assert/strict";
import test from "node:test";
import { judge } from "../rules.mjs";

const WHITE = [255, 255, 255];
const SHEET = [247, 246, 244];
const FOUND = { boxes: [], icons: [], shadows: [], repeats: [], empty: [], texts: [], marks: [], tints: [], darkened: [], controls: [], sheets: [[...WHITE, 1], [...SHEET, 1]], panel: [...SHEET, 1] };
/** A 200px white page with one 100px box of `fill` in its middle. */
const page = (fill) => ({ width: 200, height: 200, at: (x, y) => (x >= 50 && x < 150 && y >= 50 && y < 150 ? fill : WHITE) });
const edges = [[53, 100, 46, 100], [147, 100, 154, 100], [100, 53, 100, 46], [100, 147, 100, 154]].map(([ix, iy, ox, oy]) => [ix, iy, ox, oy, ox, oy]);
const box = { cls: "box", text: "", left: 50, top: 50, right: 150, bottom: 150, round: true, plain: true, at: edges };
/** Nothing scrolls: the whole page is in view. */
const scroller = { top: 0, bottom: 200 };
const rules = (found, fill, theme = "light", how) => judge({ ...FOUND, ...found }, page(fill), theme, how).map((f) => f.rule);

test("a box is judged against the pixels round it, in one theme alone", () => {
  assert.deepEqual(rules({ boxes: [box] }, SHEET), []);
  assert.deepEqual(rules({ boxes: [box] }, WHITE), ["a box is the shade of what it sits on"]);
  assert.deepEqual(rules({ boxes: [box] }, [226, 226, 223]), ["a grey outside the approved few"]);
});

test("a menu wears the sheet colour", () => {
  assert.deepEqual(rules({ boxes: [{ ...box, floating: true }], sheets: [...FOUND.sheets, [236, 233, 229, 1]] }, [236, 233, 229]), ["a menu or pop-up is not the sheet colour"]);
});

test("words answer to their own theme's bar, and what is always dark to dark's", () => {
  const run = { cls: "", text: "hi", left: 60, top: 60, right: 100, bottom: 80, scroller, colour: [140, 140, 140, 1] };
  assert.deepEqual(rules({ texts: [run] }, SHEET), ["text is hard to read"]);
  assert.deepEqual(rules({ texts: [{ ...run, media: true }] }, SHEET), []);
});

test("a line half scrolled away is judged on the half that shows", () => {
  const bubble = [0, 90, 160];
  const run = { cls: "", text: "hi", left: 60, top: 30, right: 100, bottom: 60, colour: [255, 255, 255, 1] };
  assert.deepEqual(rules({ texts: [{ ...run, scroller: { top: 50, bottom: 200 } }] }, bubble), []);
  assert.deepEqual(rules({ texts: [{ ...run, scroller }] }, bubble), ["text is hard to read"]);
});

test("a faded icon counts at rest, not while a control fades under the pointer or a press", () => {
  const icon = { cls: "", text: "", colour: [0, 0, 0, 1], opacity: 0.6 };
  assert.deepEqual(rules({ icons: [icon] }, SHEET), ["a faded icon"]);
  assert.deepEqual(rules({ icons: [icon] }, SHEET, "light", { hovered: true }), []);
  assert.deepEqual(rules({ icons: [{ ...icon, isPressed: true }] }, SHEET), []);
});

test("words on a gradient answer to the pixels round them", () => {
  const sky = { width: 200, height: 200, at: (x) => [40, 120 + Math.floor(x / 2), 255] };
  const run = (colour) => ({ ...FOUND, texts: [{ cls: "", text: "hi", left: 10, top: 60, right: 190, bottom: 80, scroller, large: true, colour }] });
  assert.equal(judge(run([90, 110, 170, 1]), sky, "light").length, 1);
  assert.equal(judge(run([10, 10, 20, 1]), sky, "light").length, 0);
});

test("an icon wears the full colour, except in a button, where it matches its words", () => {
  const [word, bright] = [[179, 38, 30, 1], [226, 87, 76, 1]];
  const icon = { cls: "icon", text: "", left: 0, top: 0, right: 16, bottom: 16, colour: word, opacity: 1 };
  assert.deepEqual(rules({ darkened: [[word, bright]], icons: [icon] }, WHITE), ["an icon wears the word's darker shade"]);
  assert.deepEqual(rules({ darkened: [[word, bright]], icons: [{ ...icon, isWorded: true }] }, WHITE), []);
});
