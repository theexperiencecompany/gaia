import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { EnvCategory } from "../../src/lib/env-parser.js";
import { AlternativeGroupSelectionStep } from "../../src/ui/screens/init.js";
import { renderOn, tick } from "./fake-terminal.js";

const KEY = { up: "\u001B[A", down: "\u001B[B", enter: "\r", space: " " };

const provider = (name: string, key: string): EnvCategory => ({
  name,
  description: "",
  affectedFeatures: "",
  requiredInProd: true,
  allRequired: true,
  selfhostSetup: false,
  variables: [
    {
      name: key,
      required: true,
      category: name,
      description: "",
      affectedFeatures: "",
      defaultValue: undefined,
    },
  ],
});

let unmount = (): void => undefined;
afterEach(() => unmount());

async function openStep() {
  const onSubmit = vi.fn();
  const screen = renderOn(
    createElement(AlternativeGroupSelectionStep, {
      alternatives: [
        provider("OpenAI", "OPENAI_API_KEY"),
        provider("Gemini", "GEMINI_API_KEY"),
      ],
      onSubmit,
    }),
    100,
    40,
    { debug: true },
  );
  unmount = () => screen.app.unmount();
  await tick();
  const press = async (...keys: string[]): Promise<void> => {
    for (const key of keys) {
      const before = screen.written();
      screen.type(key);
      // A key that changes nothing draws nothing, so the wait for a redraw has an end.
      for (let i = 0; i < 25 && screen.written() === before; i++) await tick();
      await tick();
    }
  };
  return { onSubmit, press, written: screen.written };
}

describe("choosing an AI provider in the setup wizard", () => {
  it("submits the key typed for the provider that was turned on", async () => {
    const { onSubmit, press } = await openStep();
    await press(KEY.space, KEY.down, "sk-1", KEY.enter, KEY.down, KEY.enter);
    expect(onSubmit).toHaveBeenCalledWith(["OpenAI"], {
      OPENAI_API_KEY: "sk-1",
    });
  });

  it("asks for a provider when none is on, and stays on submit when down is pressed there", async () => {
    const { onSubmit, press, written } = await openStep();
    await press(KEY.down, KEY.down, KEY.down, KEY.enter);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(written()).toContain("Enable at least one provider");
  });

  it("turns a provider back off, and goes back up from submit", async () => {
    const { onSubmit, press, written } = await openStep();
    await press(KEY.space, KEY.space, KEY.down, KEY.down, KEY.up, KEY.space);
    await press(KEY.down, "g-1", KEY.enter, KEY.enter);
    expect(written()).toContain("Gemini");
    expect(onSubmit).toHaveBeenCalledWith(["Gemini"], {
      GEMINI_API_KEY: "g-1",
    });
  });
});
