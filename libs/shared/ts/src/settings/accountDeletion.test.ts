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
  pro_until: null,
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
    deletionFacts({ grace_days: 14, ends }, "en-US").join(" "),
    restoreFacts({ ends }, "en-US").join(" "),
  ];
  const PAID = {
    ...NOTHING,
    subscription: true,
    pro_until: "2027-01-20T12:00:00Z",
  };

  it("says how long Pro lasts after a restore, and asks nobody who paid to subscribe", () => {
    for (const words of said(PAID)) {
      expect(words).toMatch(/Pro until January 20, 2027/);
      expect(words).not.toMatch(/subscribe again|ends now/);
    }
    expect(restoreFacts({ ends: { ...PAID, apps: true } }, "en-US")).toEqual([
      "After restoring it, you'll have Pro until January 20, 2027 and need to reconnect your apps.",
    ]);
  });

  it("promises no Pro once the paid days are over", () => {
    const [before, after] = said({ ...PAID, pro_until: null });
    expect(before).toMatch(/ends now/);
    expect(after).toBe("After restoring it, you'll need to subscribe again.");
    expect(before + after).not.toMatch(/Pro/);
  });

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
