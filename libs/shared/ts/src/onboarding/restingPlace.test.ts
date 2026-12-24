import { describe, expect, it } from "vitest";

import { type Row, restingPlace } from "./restingPlace";

const bubble = (top: number, bottom: number): Row => ({
  top,
  bottom,
  canStart: true,
});
const answers = (top: number, bottom: number): Row => ({
  top,
  bottom,
  canStart: false,
});

describe("restingPlace", () => {
  const question = [bubble(0, 40), bubble(46, 150), bubble(156, 196)];

  it("starts at the first bubble when the whole turn fits", () => {
    const rows = [...question, answers(208, 440)];

    expect(restingPlace(rows, 500)).toEqual({ anchorTop: 0, hidden: 0 });
  });

  it("starts lower, at a bubble's own top, when it does not", () => {
    const rows = [...question, answers(208, 440)];

    expect(restingPlace(rows, 400)).toEqual({ anchorTop: 46, hidden: 0 });
  });

  it("starts at the question when even its answers do not fit", () => {
    const rows = [...question, answers(208, 900)];

    expect(restingPlace(rows, 400)).toEqual({ anchorTop: 156, hidden: 344 });
  });

  it("never starts at a row that may not, however well it would fit", () => {
    const earlier = { ...bubble(0, 40), canStart: false };

    expect(restingPlace([earlier, bubble(60, 100)], 500)).toEqual({
      anchorTop: 60,
      hidden: 0,
    });
  });

  it("has nowhere to rest before anything is said", () => {
    expect(restingPlace([], 500)).toBeNull();
  });
});
