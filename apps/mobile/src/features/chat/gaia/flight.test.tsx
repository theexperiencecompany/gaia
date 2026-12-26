import { describe, expect, it } from "vitest";
import { ARRIVED, hasJumped, setOff, settle } from "./flight";

const HEADER = { x: 195, y: 82, size: 48 };
const BESIDE_LINE = { x: 39, y: 600, size: 46 };
const FRAME = 1000 / 60;

describe("GAIA on its way to another place", () => {
  it("starts from exactly where it was, so it never jumps", () => {
    const drift = setOff(ARRIVED, HEADER, BESIDE_LINE);
    expect(BESIDE_LINE.x + drift.x).toBe(HEADER.x);
    expect(BESIDE_LINE.y + drift.y).toBe(HEADER.y);
    expect(BESIDE_LINE.size + drift.size).toBe(HEADER.size);
  });

  it("is there within a second, and then stands still", () => {
    let drift = setOff(ARRIVED, HEADER, BESIDE_LINE);
    for (let frame = 0; frame < 60; frame += 1) drift = settle(drift, FRAME);
    expect(drift).toEqual(ARRIVED);
  });

  it("lands in the same place however slow the phone draws", () => {
    let drift = setOff(ARRIVED, HEADER, BESIDE_LINE);
    for (let frame = 0; frame < 12; frame += 1) drift = settle(drift, 100);
    expect(drift).toEqual(ARRIVED);
  });

  it("keeps its speed when it is sent elsewhere halfway", () => {
    const halfway = settle(setOff(ARRIVED, HEADER, BESIDE_LINE), 150);
    const turned = setOff(halfway, BESIDE_LINE, HEADER);
    expect(turned.vy).toBe(halfway.vy);
    expect(HEADER.y + turned.y).toBeCloseTo(BESIDE_LINE.y + halfway.y);
  });

  it("stays on a line that scrolls, and flies after one that jumps", () => {
    expect(hasJumped(BESIDE_LINE, { ...BESIDE_LINE, y: 580 })).toBe(false);
    expect(hasJumped(BESIDE_LINE, { ...BESIDE_LINE, y: 500 })).toBe(true);
  });
});
