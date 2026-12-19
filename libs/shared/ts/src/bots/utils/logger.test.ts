import { afterEach, describe, expect, it, vi } from "vitest";
import { emitBotLogLine } from "./logger";

const MAX_JSON_LINE_BYTES = 200_000;

/** Every line the logger writes during body, parsed. */
function captureLines(body: () => void): Record<string, unknown>[] {
  const lines: string[] = [];
  const spy = vi.spyOn(console, "info").mockImplementation((line: unknown) => {
    if (typeof line === "string") lines.push(line);
  });
  try {
    body();
  } finally {
    spy.mockRestore();
  }
  return lines.map((line) => JSON.parse(line) as Record<string, unknown>);
}

afterEach(() => vi.restoreAllMocks());

describe("the log line size cap counts UTF-8 bytes", () => {
  it.each([
    ["ascii", "plain ascii text"],
    ["two-byte", "é"],
    ["three-byte", "漢"],
    ["four-byte emoji", "😀"],
    ["lone high surrogate", "\uD800"],
    ["lone low surrogate", "a\uDC00b"],
  ])("TextEncoder counts %s as Buffer.byteLength does", (_name, text) => {
    expect(new TextEncoder().encode(text).length).toBe(
      Buffer.byteLength(text, "utf8"),
    );
  });

  it("counts a lone surrogate as the 3 bytes of U+FFFD", () => {
    expect(new TextEncoder().encode("\uD800").length).toBe(3);
    expect(Buffer.byteLength("\uD800", "utf8")).toBe(3);
  });

  it("truncates a line whose characters fit but whose bytes do not", () => {
    // 70,000 three-byte characters: under the cap in UTF-16 units, over it in bytes.
    const message = "漢".repeat(70_000);
    const [line] = captureLines(() =>
      emitBotLogLine("info", "shared", "test", message),
    );
    expect(line.line_truncated).toBe(true);
    expect(line.original_size_bytes).toBeGreaterThan(MAX_JSON_LINE_BYTES);
    expect(line.original_size_bytes).toBeGreaterThanOrEqual(
      Buffer.byteLength(message, "utf8"),
    );
  });

  it("keeps a multibyte line under the cap whole", () => {
    const message = "é漢😀".repeat(1_000);
    const [line] = captureLines(() =>
      emitBotLogLine("info", "shared", "test", message),
    );
    expect(line.line_truncated).toBeUndefined();
    expect(line.message).toBe(message);
  });
});
