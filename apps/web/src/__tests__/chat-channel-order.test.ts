import { describe, expect, it } from "vitest";
import {
  type ReachPlace,
  usableInPriorityOrder,
  usablePlaces,
  withPlaceFirst,
} from "@/features/settings/utils/chatChannelOrder";

const order: ReachPlace[] = ["telegram", "whatsapp", "slack"];

describe("usablePlaces", () => {
  it("offers the phone first, and only while one can be reached", () => {
    expect(
      usablePlaces({ priority: [], phone_reachable: true }, ["slack"]),
    ).toEqual(["mobile", "slack"]);
    expect(
      usablePlaces({ priority: [], phone_reachable: false }, ["slack"]),
    ).toEqual(["slack"]);
  });
});

describe("usableInPriorityOrder", () => {
  it("keeps the stored order and drops the unlinked platforms", () => {
    expect(usableInPriorityOrder(order, ["slack", "telegram"])).toEqual([
      "telegram",
      "slack",
    ]);
  });

  it("appends a linked platform the stored order never mentioned", () => {
    expect(usableInPriorityOrder(["slack"], ["slack", "discord"])).toEqual([
      "slack",
      "discord",
    ]);
  });
});

describe("withPlaceFirst", () => {
  it("moves the chosen platform to the front and keeps the rest of the linked order", () => {
    expect(
      withPlaceFirst(
        ["telegram", "whatsapp", "slack"],
        ["telegram", "whatsapp", "slack"],
        "slack",
      ),
    ).toEqual(["slack", "telegram", "whatsapp"]);
  });

  it("keeps unlinked platforms at the tail so relinking restores their place", () => {
    expect(
      withPlaceFirst(
        ["discord", "telegram", "whatsapp"],
        ["telegram", "whatsapp"],
        "whatsapp",
      ),
    ).toEqual(["whatsapp", "telegram", "discord"]);
  });

  it("includes a linked platform the stored order never mentioned", () => {
    expect(
      withPlaceFirst(["telegram"], ["telegram", "imessage"], "telegram"),
    ).toEqual(["telegram", "imessage"]);
  });

  it("leaves out a phone that was not among the choices, so it leads once it is in reach", () => {
    expect(
      withPlaceFirst(
        ["mobile", "telegram", "slack"],
        ["telegram", "slack"],
        "slack",
      ),
    ).toEqual(["slack", "telegram"]);
  });

  it("keeps the phone behind a chat app chosen over it", () => {
    expect(
      withPlaceFirst(
        ["mobile", "telegram"],
        ["mobile", "telegram"],
        "telegram",
      ),
    ).toEqual(["telegram", "mobile"]);
  });

  it("does not mutate the input", () => {
    const stored: ReachPlace[] = ["telegram", "whatsapp"];
    withPlaceFirst(stored, stored, "whatsapp");
    expect(stored).toEqual(["telegram", "whatsapp"]);
  });
});
