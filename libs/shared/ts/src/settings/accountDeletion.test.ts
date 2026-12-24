import { describe, expect, it } from "vitest";
import { ApiError } from "../api/apiError";
import type { DeletionEnds } from "../api/generated";
import {
  deletionFacts,
  isAccountBeingDeleted,
  lockedAccountMessage,
  restoreFacts,
} from "./accountDeletion";

const NOTHING: DeletionEnds = {
  subscription: false,
  apps: false,
  apple_subscription: false,
};

describe("the words of account deletion", () => {
  it("names the wait the API sends, never a number of its own", () => {
    expect(deletionFacts({ grace_days: 9, ends: NOTHING })[0]).toContain(
      "In 9 days",
    );
  });

  const said = (ends: DeletionEnds) => [
    deletionFacts({ grace_days: 14, ends }).join(" "),
    restoreFacts({ ends }).join(" "),
  ];

  it("names nothing the person does not have", () => {
    for (const words of said(NOTHING))
      expect(words).not.toMatch(/subscri|apps|Apple/i);
  });

  it("names the subscription alone, the apps alone, or both", () => {
    for (const words of said({ ...NOTHING, subscription: true })) {
      expect(words).toMatch(/subscri/);
      expect(words).not.toMatch(/apps|Apple/);
    }
    for (const words of said({ ...NOTHING, apps: true })) {
      expect(words).toMatch(/apps/);
      expect(words).not.toMatch(/subscri|Apple/);
    }
    for (const words of said({ ...NOTHING, subscription: true, apps: true })) {
      expect(words).toMatch(/subscri.*apps/);
    }
  });

  it("tells someone Apple still charges to cancel there, before and after deleting", () => {
    for (const words of said({ ...NOTHING, apple_subscription: true })) {
      expect(words).toMatch(/Apple subscription keeps charging/);
      expect(words).not.toMatch(/subscription ends|subscribe again/);
    }
  });

  it("writes the erase date out in full", () => {
    expect(lockedAccountMessage("2027-01-07T12:00:00Z", "en-US")).toContain(
      "January 7, 2027",
    );
  });

  it("knows the lock from any other refusal", () => {
    const refusal = (code: string) =>
      ApiError.fromBody(403, { message: "no", code });
    expect(isAccountBeingDeleted(refusal("ACCOUNT_BEING_DELETED"))).toBe(true);
    expect(isAccountBeingDeleted(refusal("INTEGRATION_NOT_CONNECTED"))).toBe(
      false,
    );
    expect(isAccountBeingDeleted(new Error("offline"))).toBe(false);
  });
});
