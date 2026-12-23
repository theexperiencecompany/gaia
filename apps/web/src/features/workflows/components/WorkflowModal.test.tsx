// @vitest-environment jsdom
/** The editor's code is heavy, so a closed modal must not render it, and an opened one must survive closing. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("./WorkflowModalDialog", () => ({
  default: ({ isOpen }: { isOpen: boolean }) => (
    <p>{isOpen ? "editor open" : "editor closed"}</p>
  ),
}));
vi.mock("@/lib/idle", () => ({ whenIdle: vi.fn() }));

const { default: WorkflowModal } = await import("./WorkflowModal");

const modal = (isOpen: boolean) => (
  <WorkflowModal isOpen={isOpen} onOpenChange={vi.fn()} mode="create" />
);

describe("WorkflowModal", () => {
  it("renders no editor until it first opens", () => {
    render(modal(false));
    expect(screen.queryByText(/editor/)).toBeNull();
  });

  it("opens the editor, then keeps it mounted so it can animate closed", async () => {
    const { rerender } = render(modal(false));
    rerender(modal(true));
    await screen.findByText("editor open");
    rerender(modal(false));
    expect(screen.getByText("editor closed")).toBeTruthy();
  });
});
