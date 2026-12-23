import assert from "node:assert/strict";
import test from "node:test";
import { lostInLight, smears } from "../review/theme.mjs";

const none = { texts: [], icons: [], smears: [] };
const text = (ratio, extra = {}) => ({ ...none, texts: [{ text: "Save", cls: "x", large: false, ratio, ...extra }] });
const icon = (share) => ({ ...none, icons: [{ text: "<img> GitHub", cls: "x", share }] });

/** 60px wide, painted per row by `shade(y)`. */
function image(height, shade) {
  const width = 60;
  const data = Buffer.alloc(width * height * 4, 255);
  for (let y = 0; y < height; y += 1) for (let x = 0; x < width; x += 1) data.fill(shade(y), (y * width + x) * 4, (y * width + x) * 4 + 3);
  return { width, height, data };
}

test("text that turns unreadable in light is lost", () => {
  assert.equal(lostInLight(text(12), text(1.4)).length, 1);
});

test("text dark already gets wrong is not light's regression", () => {
  assert.deepEqual(lostInLight(text(3), text(2.9)), []);
});

test("text only light shows still has to be readable", () => {
  assert.equal(lostInLight(none, text(2)).length, 1);
});

test("a white logo that vanishes on light is lost, a white tile whose mark shows is not", () => {
  assert.equal(lostInLight(icon(0.6), icon(0)).length, 1);
  assert.deepEqual(lostInLight(icon(1), icon(0.2)), []);
});

test("a dark picture fading into a white page is a smear, a clean edge is not", () => {
  const fade = image(400, (y) => (y < 100 ? 0 : y > 300 ? 255 : Math.round(((y - 100) / 200) * 255)));
  assert.equal(smears(fade).length, 1);
  assert.deepEqual(smears(image(400, (y) => (y < 200 ? 0 : 255))), []);
});
