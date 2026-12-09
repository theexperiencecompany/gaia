import {
  BOT_FAILURE_REASON,
  classifyBotFailure,
  formatBotError,
  GaiaApiError,
} from "@gaia/shared/bots";
import { describe, expect, it } from "vitest";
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

  it("is not retried and is not an alertable lost reply", () => {
    expect(isTransientBotFailure(BOT_FAILURE_REASON.MAINTENANCE)).toBe(false);
    expect(isLostReply(BOT_FAILURE_REASON.MAINTENANCE)).toBe(false);
  });

  it("tells the user to send the message again, because it was dropped", () => {
    expect(formatBotError(maintenance())).toBe(
      "GAIA is being upgraded. Please send that again in a few minutes.",
    );
  });
});
