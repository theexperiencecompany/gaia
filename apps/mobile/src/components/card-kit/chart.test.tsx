import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Chart } from "./chart";

const fills = vi.hoisted(() => [] as unknown[]);
vi.mock("react-native-svg", () => {
  const Shape = ({ fill, children }: { fill?: string; children?: unknown }) => {
    fills.push(fill);
    return children ?? null;
  };
  return { default: Shape, Line: Shape, Path: Shape, Rect: Shape, Text: Shape };
});
vi.mock("uniwind", () => ({
  useUniwind: () => ({ theme: "light" }),
  withUniwind: <T,>(component: T) => component,
  useCSSVariable: (names: string[]) => names,
  useResolveClassNames: (classes: string) => ({ color: `words ${classes}` }),
}));

it("draws in the accent itself, not the dark one light gives to words", () => {
  render(
    <Chart
      data={{
        title: "Sales",
        type: "bar",
        x_label: "",
        y_label: "",
        elements: [
          { label: "Mon", value: 3, group: "" },
          { label: "Tue", value: 5, group: "" },
        ],
      }}
    />,
  );
  expect(fills).toContain("--color-accent");
});
