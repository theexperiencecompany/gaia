import {
  BOT_FAILURE_REASON,
  classifyBotFailure,
  formatBotError,
  GaiaApiError,
} from "@gaia/shared/bots";
import { describe, expect, it } from "vitest";
import { listActiveUntilAnswered } from "../../../../../libs/shared/ts/src/bots/adapter/resume-list";
import { isLostReply } from "../../../../../libs/shared/ts/src/bots/delivery-failures";
import { isTransientBotFailure } from "../../../../../libs/shared/ts/src/bots/utils/failure-reasons";

const maintenance = () =>
  new GaiaApiError("API error: 503", 503, {
    code: "MAINTENANCE",
    message: "GAIA is being upgraded. It will be back in a few minutes.",
  });

describe("maintenance 503", () => {
  it("is classified as maintenance", () => {
    expect(classifyBotFailure(maintenance())).toBe(
      BOT_FAILURE_REASON.MAINTENANCE,
    );
  });

  it("leaves a 503 without the code a plain server error", () => {
    expect(classifyBotFailure(new GaiaApiError("API error: 503", 503))).toBe(
      BOT_FAILURE_REASON.SERVER_ERROR,
    );
  });

  it("is transient, and not an alertable lost reply", () => {
    expect(isTransientBotFailure(BOT_FAILURE_REASON.MAINTENANCE)).toBe(true);
    expect(isLostReply(BOT_FAILURE_REASON.MAINTENANCE)).toBe(false);
  });

  // Regression for #2226: a bot booted in the window gave up its resume list and never followed again.
  it("keeps the startup resume list asking until the API is back", async () => {
    let calls = 0;
    const list = async () => {
      calls += 1;
      if (calls === 1) throw maintenance();
      return [];
    };

    const active = await listActiveUntilAnswered(
      list,
      new AbortController().signal,
    );

    expect(active).toEqual([]);
    expect(calls).toBe(2);
  });

  it("tells the user to send the message again, because it was dropped", () => {
    expect(formatBotError(maintenance())).toBe(
      "GAIA is being upgraded. Please send that again in a few minutes.",
    );
  });
});
