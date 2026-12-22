import { describe, expect, it } from "vitest";
import { resolveToolIcon } from "./resolve-tool-icon";

const SERVER_LOGO = "https://cdn.example.com/logo.png";

describe("resolveToolIcon", () => {
  it("shows the server's logo over ours, for a glyph category too", () => {
    expect(resolveToolIcon("gmail", SERVER_LOGO)?.src).toBe(SERVER_LOGO);
    expect(resolveToolIcon("todos", SERVER_LOGO)?.src).toBe(SERVER_LOGO);
  });

  it("uses our logo when the server's address cannot be drawn", () => {
    expect(resolveToolIcon("gmail", "gmail")?.src).toBe(
      "/images/icons/gmail.webp",
    );
  });

  it("has GAIA's own mark, under its alias as well", () => {
    expect(resolveToolIcon("gaia")?.src).toBe("/brand/gaia_logo.svg");
    expect(resolveToolIcon("GAIA knowledge guide")?.src).toBe(
      "/brand/gaia_logo.svg",
    );
  });

  it("draws a glyph for a category without a logo, and nothing for an unknown one", () => {
    expect(resolveToolIcon("todos")).toMatchObject({ src: null });
    expect(resolveToolIcon("todos")?.glyph).toMatch(/Icon$/);
    expect(resolveToolIcon("no-such-tool")).toBeNull();
    expect(resolveToolIcon("no-such-tool", SERVER_LOGO)?.src).toBe(SERVER_LOGO);
  });
});
