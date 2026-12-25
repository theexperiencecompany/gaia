import { ApiError } from "@gaia/shared/api/apiError";
import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { describe, expect, it } from "vitest";
import { type Session, useSessionStore } from "@/lib/session";
import { lastSeenMascot, rememberMascot } from "../last-seen";
import { failureNote } from "./notes";

describe("what GAIA says when something did not load", () => {
  it("only blames the connection when GAIA was never reached", () => {
    expect(failureNote(new ApiError("", 0)).line).toContain("connection");
    expect(failureNote(new ApiError("", 500)).line).toBe(
      "It's on my side, not yours.",
    );
  });
});

describe("the GAIA the app opens with", () => {
  const session = (id: string) =>
    ({ origin: "https://a", user: { id } }) as unknown as Session;
  const theirs = { ...DEFAULT_MASCOT, skin: "samurai" as const };

  it("is the one last seen, from the first frame", () => {
    rememberMascot(theirs);
    useSessionStore.getState().setSession(session("ada"));
    expect(lastSeenMascot()).toEqual(theirs);
  });

  it("is never someone else's after they sign out", () => {
    useSessionStore.getState().setSession(session("ada"));
    rememberMascot(theirs);
    useSessionStore.getState().setSignedOut();
    expect(lastSeenMascot()).toEqual(DEFAULT_MASCOT);
  });
});
