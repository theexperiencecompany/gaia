// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GaiaWordmark } from "./GaiaWordmark";

describe("GaiaWordmark", () => {
  it("is one picture, so a page never loads the other theme's logo or loads its own late", () => {
    const { container } = render(<GaiaWordmark width={100} height={30} />);

    expect(screen.getAllByRole("img", { name: "GAIA" })).toHaveLength(1);
    expect(container.querySelector("img")).toBeNull();
  });
});
