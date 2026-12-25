import type { ApprovalRequestData } from "@gaia/shared/chat/approvals";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../components/chat/Composer";
import { approval } from "../dev/made-up-rows";
import { SlotsProvider } from "./slots";

// The phone's own pickers, and nothing of a question.
vi.mock("@/features/chat/attachments", () => ({
  pickFiles: vi.fn(),
  pickPhotos: vi.fn(),
  takePhoto: vi.fn(),
}));
vi.mock("../components/chat/AttachmentStrip", () => ({
  AttachmentStrip: () => null,
}));
vi.mock("../components/chat/ToolChip", () => ({ ToolChip: () => null }));
vi.mock("../components/chat/ToolPicker", () => ({ ToolPicker: () => null }));

const TO_SAM = approval("sam", {
  action: "Send an email",
  headline: "Send an email to Sam",
});
const TO_TEAM = approval(
  "team",
  { action: "Post a message", headline: "Tell the team" },
  { integration_name: "Slack" },
);

const decide = vi.fn();
const nothing = () => undefined;
const box = (asks: readonly ApprovalRequestData[], draft = "") => (
  <SlotsProvider value={() => nothing}>
    <Composer
      value={draft}
      onChangeText={nothing}
      onSend={nothing}
      onStop={nothing}
      busy
      asks={asks}
      onDecide={decide}
    />
  </SlotsProvider>
);

beforeEach(() => {
  decide.mockReset();
  decide.mockResolvedValue(true);
});

describe("GAIA asking in the message box", () => {
  it("asks the first of several, and says how many more there are", () => {
    render(box([TO_SAM, TO_TEAM]));
    expect(screen.getByTestId("ask-question")).toHaveProperty(
      "textContent",
      "Send an email to Sam?",
    );
    expect(screen.getByTestId("ask-yes").textContent).toBe("Send");
    expect(screen.getByTestId("ask-more").textContent).toBe(
      "1 more after this",
    );
  });

  it("sends yes and no for the approval on screen, once", async () => {
    decide.mockReturnValue(new Promise(nothing));
    render(box([TO_SAM, TO_TEAM]));
    fireEvent.click(screen.getByTestId("ask-no"));
    fireEvent.click(screen.getByTestId("ask-yes"));
    expect(decide.mock.calls).toEqual([["sam", "deny", undefined]]);
  });

  it("can be answered again after a decision that did not go through", async () => {
    decide.mockResolvedValueOnce(false);
    render(box([TO_SAM]));
    fireEvent.click(screen.getByTestId("ask-yes"));
    await waitFor(() => {
      fireEvent.click(screen.getByTestId("ask-yes"));
      expect(decide).toHaveBeenCalledTimes(2);
    });
  });

  it("asks once more before running what was asked days ago", () => {
    render(box([{ ...TO_SAM, asked_at: "2020-01-01T00:00:00Z" }]));
    fireEvent.click(screen.getByTestId("ask-yes"));
    expect(decide).not.toHaveBeenCalled();
    expect(screen.getByTestId("ask-question").textContent).toBe(
      "Still want this?",
    );
    fireEvent.click(screen.getByTestId("ask-yes"));
    expect(decide).toHaveBeenCalledWith("sam", "approve", undefined);
  });

  it("gives the message they were writing back once nothing waits", () => {
    const { rerender } = render(box([TO_SAM], "Also book"));
    expect(screen.getByTestId("composer-input")).toHaveProperty("value", "");
    rerender(box([], "Also book"));
    expect(screen.getByTestId("composer-input")).toHaveProperty(
      "value",
      "Also book",
    );
  });
});
