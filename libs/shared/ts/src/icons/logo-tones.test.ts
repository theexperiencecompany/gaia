import { expect, it } from "vitest";
import { logoToneOf } from "./logo-tones";

it("turns a white logo dark and draws a line round a white tile, wherever it is served from", () => {
  expect(logoToneOf("/images/icons/github.png")).toBe("flip");
  expect(logoToneOf("https://heygaia.io/images/icons/github.png")).toBe("flip");
  expect(logoToneOf("/images/icons/notion.webp")).toBe("edge");
});

it("leaves a logo that already reads, and one that is not ours", () => {
  expect(logoToneOf("/images/icons/gmail.webp")).toBeUndefined();
  expect(logoToneOf("https://cdn.example.com/logo.png")).toBeUndefined();
});
