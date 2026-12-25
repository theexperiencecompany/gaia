import { expect, it } from "vitest";
import { pickStarterPrompts, withFirst } from "./starterPrompts";

it("offers what the moment asks for first, once, and no more lines than usual", () => {
  const usual = pickStarterPrompts("founder");
  const [known] = usual;
  const shown = withFirst(
    [
      { prompt: "Prep me for Design review", icon: "calendar" },
      { prompt: known.prompt, icon: "mail" },
    ],
    usual,
  );
  expect(shown).toHaveLength(usual.length);
  expect(shown[0].prompt).toBe("Prep me for Design review");
  expect(shown.filter(({ prompt }) => prompt === known.prompt)).toHaveLength(1);
});
