import { expect, it } from "vitest";
import { colourSettings } from "./colourSettings";
import { composeLook } from "./composeLook";
import { DEFAULT_MASCOT } from "./options";

const { colours } = composeLook(DEFAULT_MASCOT);
const settingsOf = (changed: Partial<typeof colours>) =>
  Object.fromEntries(colourSettings({ colours: { ...colours, ...changed } }));

it("paints solid, lets the glow through, and hides what has no colour", () => {
  const settings = settingsOf({
    eyeRim: "#4fcaff",
    eyeGlow: "#14b8ff",
    shineDots: null,
  });

  expect(settings.eyeRim).toBe(0xff4fcaff);
  expect(settings.eyeGlow).toBe(0x8c14b8ff);
  expect(settings.shineDots).toBe(0);
});
