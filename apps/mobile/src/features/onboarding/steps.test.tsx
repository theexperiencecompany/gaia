import { expect, it } from "vitest";
import { createPassedSteps } from "./passed-steps";
import {
  ORDER,
  PROGRESS_STEPS,
  progressAt,
  type Standing,
  stepAt,
  stepBefore,
} from "./steps";

const NEW: Standing = {
  hasMet: false,
  questionIndex: 0,
  isSaved: false,
  isPaid: false,
  passed: [],
};
const ANSWERED: Standing = { ...NEW, hasMet: true, questionIndex: 3 };

it("goes through every step in order", () => {
  expect(stepAt(NEW)).toBe("hello");
  expect(stepAt({ ...NEW, hasMet: true })).toBe("job");
  expect(stepAt({ ...NEW, hasMet: true, questionIndex: 2 })).toBe("source");
  expect(stepAt(ANSWERED)).toBe("customise");
  const dressed: Standing = { ...ANSWERED, passed: ["customise"] };
  expect(stepAt(dressed)).toBe("plan");
  const paid: Standing = { ...dressed, isSaved: true, isPaid: true };
  expect(stepAt(paid)).toBe("inbox");
  expect(stepAt({ ...paid, passed: ["customise", "inbox"] })).toBe("reach");
});

it("never leaves the plan before the answers are saved, also for someone who paid", () => {
  const passed: Standing["passed"] = ["customise", "inbox"];
  const paid: Standing = { ...ANSWERED, isPaid: true, passed };
  expect(stepAt(paid)).toBe("plan");
  expect(stepAt({ ...paid, isSaved: true })).toBe("reach");
  expect(stepAt({ ...paid, isSaved: true, passed: [...passed, "reach"] })).toBe(
    "chat",
  );
});

it("does not say hello again to someone who was half way", () => {
  expect(stepAt({ ...NEW, questionIndex: 1 })).toBe("needs");
});

it("fills one bar for each step after hello", () => {
  expect(ORDER.map(progressAt)).toEqual(ORDER.map((_step, index) => index));
  expect(progressAt("chat")).toBe(PROGRESS_STEPS);
});

it("goes back only where that undoes something", () => {
  expect(ORDER.map(stepBefore)).toEqual([
    undefined,
    undefined,
    "job",
    "needs",
    undefined,
    "customise",
    undefined,
    undefined,
  ]);
});

it.each([
  ["inbox", []],
  ["inbox customise", ["customise"]],
  ["inbox customise reach", ["customise", "reach"]],
  ["customise", ["customise"]],
  ["customise inbox", ["customise", "inbox"]],
])(
  "offers Gmail again to someone who was past it before paying: %s",
  (kept, passed) => {
    const steps = createPassedSteps({
      getItem: () => kept,
      setItem: () => undefined,
      removeItem: () => undefined,
    });
    expect(steps.load("ada")).toEqual(passed);
  },
);
