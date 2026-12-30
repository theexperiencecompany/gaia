// @vitest-environment jsdom
/** The /c layout keeps the chat mounted across routes, so a conversation switch must still start from a fresh ChatPage. */
import { render, screen } from "@testing-library/react";
import { type ReactNode, useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let params: { id?: string } = {};
let mounts = 0;
let gaias = 0;

vi.mock("next/navigation", () => ({ useParams: () => params }));
vi.mock("@/features/chat/components/interface/ChatPage", () => ({
  default: () => {
    const [mount] = useState(() => ++mounts);
    return <p>mount {mount}</p>;
  },
}));

vi.mock("@/features/chat/gaia/GaiaStage", () => ({
  GaiaStage: ({ children }: { children: ReactNode }) => {
    const [gaia] = useState(() => ++gaias);
    return (
      <>
        <p>gaia {gaia}</p>
        {children}
      </>
    );
  },
}));

const { ChatRoute } = await import(
  "@/features/chat/components/interface/ChatRoute"
);

beforeEach(() => {
  params = {};
  mounts = 0;
  gaias = 0;
});

describe("ChatRoute", () => {
  it("keeps the chat shell and composer mounted across conversation switches", () => {
    params = { id: "a" };
    const { rerender } = render(<ChatRoute />);
    params = { id: "b" };
    rerender(<ChatRoute />);

    expect(screen.getByText("mount 1")).toBeTruthy();
  });

  it("keeps the one GAIA through the switch, so it flies there instead of jumping", () => {
    const { rerender } = render(<ChatRoute />);
    params = { id: "a" };
    rerender(<ChatRoute />);

    expect(screen.getByText("gaia 1")).toBeTruthy();
  });

  it("keeps the chat mounted while the conversation stays the same", () => {
    const { rerender } = render(<ChatRoute />);
    rerender(<ChatRoute />);

    expect(screen.getByText("mount 1")).toBeTruthy();
  });
});
