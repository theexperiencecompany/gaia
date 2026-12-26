// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

it("announces what is loading, as the spinner it replaced did", () => {
  render(<MascotSpinner label="Checking your subscription" />);
  expect(
    screen.getByRole("status", { name: "Checking your subscription" }),
  ).toBeTruthy();
});

it("draws each spinner from its own clips, so hiding one never blanks another", () => {
  const { container } = render(
    <>
      <MascotSpinner />
      <MascotSpinner size="inline" />
    </>,
  );
  const [page, inline] = [...container.querySelectorAll("svg")];
  const clipsOf = (svg: SVGSVGElement) =>
    [...svg.querySelectorAll("clipPath")].map((clip) => clip.id);
  const used = [...inline.querySelectorAll("[clip-path]")].map((shape) =>
    shape.getAttribute("clip-path")?.slice("url(#".length, -1),
  );

  expect(used.length).toBeGreaterThan(0);
  expect(new Set(used)).toEqual(new Set(clipsOf(inline)));
  expect(clipsOf(page).filter((id) => clipsOf(inline).includes(id))).toEqual(
    [],
  );
});
