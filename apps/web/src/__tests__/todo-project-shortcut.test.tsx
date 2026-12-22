// @vitest-environment jsdom
/** `@name` in the to-do composer files the to-do under the project it names. */
import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useTextProcessor } from "@/features/todo/hooks/useTextProcessor";

const PROJECTS = ["AI", "Email drafts", "Email", "My Work"].map((name) => ({
  id: name,
  name,
}));

describe("@project in the to-do composer", () => {
  it.each([
    ["@email", "Email"],
    ["@drafts", "Email drafts"],
    ["@work", "My Work"],
    ["@ai", "AI"],
  ])("%s picks %s", (typed, name) => {
    const { result } = renderHook(() =>
      useTextProcessor({ projects: PROJECTS }),
    );
    const { commands } = result.current.processText(`send it ${typed} soon`);
    expect(commands.project).toEqual({ id: name, name });
  });

  it("is a new project when a known name is only part of it", () => {
    const { result } = renderHook(() =>
      useTextProcessor({ projects: PROJECTS }),
    );
    const { commands } = result.current.processText("book @maintenance now");
    expect(commands.project).toEqual({ name: "maintenance" });
  });
});
