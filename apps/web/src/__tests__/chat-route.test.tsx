// @vitest-environment jsdom
/** The /c layout keeps the chat mounted across routes, so a conversation switch must still start from a fresh ChatPage. */
import { render, screen } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let params: { id?: string } = {};
let mounts = 0;

vi.mock("next/navigation", () => ({ useParams: () => params }));
vi.mock("@/features/chat/components/interface/ChatPage", () => ({
  default: () => {
    const [mount] = useState(() => ++mounts);
    return <p>mount {mount}</p>;
  },
}));

const { ChatRoute } = await import(
  "@/features/chat/components/interface/ChatRoute"
);

beforeEach(() => {
  params = {};
  mounts = 0;
});

describe("ChatRoute", () => {
  it("remounts the chat when the conversation changes", () => {
    params = { id: "a" };
    const { rerender } = render(<ChatRoute />);
    params = { id: "b" };
    rerender(<ChatRoute />);

    expect(screen.getByText("mount 2")).toBeTruthy();
  });

  it("keeps the chat mounted while the conversation stays the same", () => {
    const { rerender } = render(<ChatRoute />);
    rerender(<ChatRoute />);

    expect(screen.getByText("mount 1")).toBeTruthy();
  });
});
