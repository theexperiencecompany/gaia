import { describe, expect, it } from "vitest";
import {
  mayOffer,
  NEVER_OFFERED,
  offerAccepted,
  offeredOnce,
} from "./notificationOffer";

const START = new Date("2027-01-01T09:00:00Z");
const daysOn = (days: number) =>
  new Date(START.getTime() + days * 24 * 60 * 60 * 1000);

describe("offering notifications", () => {
  it("offers them to someone who was never asked", () => {
    expect(mayOffer(NEVER_OFFERED, START)).toBe(true);
  });

  it("asks once more a week after a no, then never again", () => {
    const declined = offeredOnce(NEVER_OFFERED, START);
    expect(mayOffer(declined, daysOn(6.99))).toBe(false);
    expect(mayOffer(declined, daysOn(7))).toBe(true);

    const declinedAgain = offeredOnce(declined, daysOn(7));
    expect(mayOffer(declinedAgain, daysOn(400))).toBe(false);
  });

  it("never asks again after a yes", () => {
    expect(mayOffer(offerAccepted(START), daysOn(400))).toBe(false);
  });
});
