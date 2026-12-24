import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { toNativeTheme } from "./native-theme.cjs";

const themeOf = (css: string, theme: string) =>
  css.slice(css.indexOf(`@variant ${theme} {`)).split("}")[0];

it("puts each side of a colour under its own theme", () => {
  const css = toNativeTheme(
    "@theme { --color-a: light-dark(#fff, rgb(0 0 0 / 0.5)); --color-b: #0bf; }",
  );
  expect(themeOf(css, "light")).toContain("--color-a: #fff;");
  expect(themeOf(css, "dark")).toContain("--color-a: rgb(0 0 0 / 0.5);");
  expect(css).toContain("--color-b: #0bf;");
});

it("takes the pair out of the middle of a value", () => {
  const css = toNativeTheme(
    "--shadow-a: 0 1px light-dark(red, blue), 0 2px light-dark(rgb(1 2 3), black);",
  );
  expect(themeOf(css, "light")).toContain("0 1px red, 0 2px rgb(1 2 3);");
  expect(themeOf(css, "dark")).toContain("0 1px blue, 0 2px black;");
});

it("leaves nothing in the shared table for the phone to read as black", () => {
  const table = readFileSync(path.join(__dirname, "colors.css"), "utf8");
  const css = toNativeTheme(table);
  expect(css).not.toContain("light-dark(");
  expect(themeOf(css, "light")).toContain("--color-page: #ffffff;");
  expect(themeOf(css, "dark")).toContain("--color-page: #111111;");
});
