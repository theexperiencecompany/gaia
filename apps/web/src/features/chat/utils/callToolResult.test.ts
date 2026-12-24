import { describe, expect, it } from "vitest";
import { toCallToolResult } from "./callToolResult";

const text = (value: string) => ({ content: [{ type: "text", text: value }] });

describe("toCallToolResult", () => {
  it("hands an app an object's data, not [object Object]", () => {
    expect(toCallToolResult({ total: 3, open: true })).toEqual(
      text('{"total":3,"open":true}'),
    );
  });

  it("passes a result that is already in the app's shape through whole", () => {
    const result = { content: [], structuredContent: { total: 3 } };
    expect(toCallToolResult(result)).toBe(result);
  });

  it("reads a bare list as the content", () => {
    const content = [{ type: "text", text: "a" }];
    expect(toCallToolResult(content)).toEqual({ content });
  });

  it.each([
    ["done", "done"],
    [7, "7"],
    [false, "false"],
  ])("sends %j as text", (result, said) => {
    expect(toCallToolResult(result)).toEqual(text(said));
  });

  it.each([null, undefined])("sends nothing for %s", (result) => {
    expect(toCallToolResult(result)).toBeUndefined();
  });
});
