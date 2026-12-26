import { ApiError } from "@shared/api";
import { describe, expect, it } from "vitest";
import { shouldRetryQuery } from "./queryClient";

describe("shouldRetryQuery", () => {
  it.each([401, 402, 404, 429])(
    "takes a %i from the API as its answer",
    (status) => {
      expect(shouldRetryQuery(0, new ApiError("refused", status))).toBe(false);
    },
  );

  it.each([
    ["a server failure", new ApiError("broken", 503)],
    ["no answer at all", new ApiError("offline", 0)],
    ["any other error", new Error("boom")],
  ])("tries again twice after %s", (_failure, error) => {
    expect(shouldRetryQuery(0, error)).toBe(true);
    expect(shouldRetryQuery(1, error)).toBe(true);
    expect(shouldRetryQuery(2, error)).toBe(false);
  });
});
