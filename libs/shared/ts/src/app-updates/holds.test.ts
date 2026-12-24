import { expect, it } from "vitest";
import { createHolds } from "./holds";

it("is held until everything that took a hold has let go", () => {
  const holds = createHolds();
  expect(holds.isHeld()).toBe(false);
  const sheet = holds.hold();
  const picker = holds.hold();
  sheet();
  sheet();
  expect(holds.isHeld()).toBe(true);
  picker();
  expect(holds.isHeld()).toBe(false);
});
