import { render } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { expect, it, vi } from "vitest";
import { Sheet } from "@/components/card-kit/sheet";
import { SettingsGroup } from "./SettingsGroup";

const drawn = vi.hoisted(() => [] as string[]);
vi.mock("react-native", async (actual) => {
  const native = await actual<typeof import("react-native")>();
  return {
    ...native,
    View: ({ className, ...rest }: { className?: string }) => {
      if (className) drawn.push(className);
      return createElement(native.View, rest);
    },
  };
});

const fillOf = (screen: ReactNode) => {
  drawn.length = 0;
  render(screen);
  return drawn
    .find((classes) => classes.includes("rounded-3xl"))
    ?.match(/bg-\S+/)?.[0];
};

it("stands off a sheet, which in light is the colour of a card on the page", () => {
  const group = <SettingsGroup>{null}</SettingsGroup>;
  expect(fillOf(group)).toBe("bg-card");
  expect(
    fillOf(
      <Sheet title="Gmail" isOpen onClose={() => undefined}>
        {group}
      </Sheet>,
    ),
  ).toBe("bg-raised");
});
