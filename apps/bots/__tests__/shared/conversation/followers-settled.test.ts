/**
 * ConversationFollowers.settled: what a test harness waits on before it reads the
 * chat. It returns once every follow has ended or waits on an approval it asked.
 */
import {
  type ConversationEventSource,
  ConversationFollowers,
} from "@gaia/shared/bots";
import { describe, expect, it } from "vitest";
import {
  approvalAsked,
  screenFrame,
  stateFrame,
  workItem,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import {
  answer,
  cursorAt,
  inbound,
  NON_EDITING,
  NOT_KEPT,
  recorder,
} from "./follower-platform";

const SETTLE_WITHIN_MS = 1000;

/** Resolves when signal aborts: a follow parked on a decision nobody makes. */
function untilAborted(signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    signal.addEventListener("abort", () => resolve(), { once: true });
  });
}

describe("settling the followed conversations", () => {
  it("returns once a follow ends beside another parked on its approval", async () => {
    // Regression: the stack's quiet check hung 120s after a bypass scenario whose follow had
    // ended, because an earlier scenario's follow stayed parked on its approval and a follow's
    // end woke nothing; settled waited on every run settling, the parked one included.
    const { surface } = recorder();
    let release: () => void = () => undefined;
    const answering = new Promise<void>((resolve) => {
      release = resolve;
    });
    const asked = approvalAsked("t1", "ap1", "Pay for the order");
    const source: ConversationEventSource = async function* (
      _ctx,
      conversationId,
      signal,
    ) {
      if (conversationId === "parked") {
        yield screenFrame([
          inbound("u1", 1, "11"),
          workItem("t1", 2, "awaiting_approval", [asked]),
        ]);
        yield stateFrame(2, "awaiting_approval");
        await untilAborted(signal);
        return;
      }
      yield screenFrame([inbound("u1", 1, "21")]);
      await answering;
      yield* answer(2, "r1", "I stopped before the final step.");
      yield stateFrame(2, "idle");
    };
    const followers = new ConversationFollowers(source, NON_EDITING, NOT_KEPT);
    const ctx = { platform: NON_EDITING.platform, platformUserId: "7" };
    followers.follow(ctx, "parked", 1, cursorAt(0), surface);
    expect(await followers.settled()).toHaveLength(1);

    followers.follow(ctx, "busy", 1, cursorAt(0), surface);
    const settled = followers.settled();
    release();
    const outcome = await Promise.race([
      settled,
      new Promise<"hung">((resolve) =>
        setTimeout(() => resolve("hung"), SETTLE_WITHIN_MS),
      ),
    ]);
    await followers.stopAll();

    expect(outcome).toEqual([{ conversationId: "parked", approvals: [asked] }]);
  });
});
