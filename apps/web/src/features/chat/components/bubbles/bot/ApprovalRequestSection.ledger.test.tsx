// @vitest-environment jsdom

import { ApprovalRequestCard } from "@shared/cards/ApprovalRequestCard";
import type { ApprovalRequestData } from "@shared/chat";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { chatApi } from "@/features/chat/api/chatApi";
import { toast } from "@/lib/toast";

vi.mock("@/features/chat/api/chatApi", () => ({
  chatApi: { postApprovalDecision: vi.fn() },
}));

vi.mock("@/lib/toast", () => ({
  toast: { error: vi.fn() },
}));

const card = (
  overrides: Partial<ApprovalRequestData> = {},
): ApprovalRequestData => ({
  approval_id: "ap_1",
  tool_call_id: "call-1",
  gated_tool_name: "GMAIL_SEND_EMAIL",
  integration_name: "gmail",
  description: {
    action: "Send an email",
    headline: 'Send an email to b@x: "Q3 numbers"',
    details: [
      { label: "To", value: "b@x" },
      { label: "Subject", value: '"Q3 numbers"' },
    ],
  },
  args_preview: { to: "b@x", thread_id: "th_42" },
  status: "waiting",
  outcome: null,
  feedback: null,
  auto_reason: null,
  ...overrides,
});

const askedAgo = (seconds: number): string =>
  new Date(Date.now() - seconds * 1000).toISOString();

describe("ApprovalRequestSection ledger UX", () => {
  beforeEach(() => {
    vi.mocked(chatApi.postApprovalDecision)
      .mockReset()
      .mockResolvedValue({ success: true });
  });

  it("leads with the server's headline and labelled details, raw arguments behind a tap", () => {
    render(
      <ApprovalRequestCard
        data={card({ auto_reason: "GAIA isn't sure you asked for this." })}
      />,
    );
    expect(
      screen.getByText('Send an email to b@x: "Q3 numbers"'),
    ).toBeDefined();
    expect(screen.getByText("Subject")).toBeDefined();
    expect(screen.getByText('"Q3 numbers"')).toBeDefined();
    expect(
      screen.getByText("GAIA isn't sure you asked for this."),
    ).toBeDefined();
    expect(screen.queryByText("th_42")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /show all details/i }));
    expect(screen.getByText("th_42")).toBeDefined();
  });

  it("shows the words that would go out without a tap", () => {
    const written = "Yes, Friday off is approved.";
    render(
      <ApprovalRequestCard
        data={card({
          description: {
            action: "Send a Slack message",
            headline: "Send a Slack message to Jo",
            details: [
              {
                label: "Message",
                value: `“${written}”`,
                expandable: true,
                written,
              },
            ],
          },
        })}
      />,
    );
    expect(screen.getByText(written)).toBeDefined();
  });

  it("shows every argument when the server has no labelled details", () => {
    render(
      <ApprovalRequestCard
        data={card({
          description: {
            action: "Run a tool",
            headline: "Run a tool",
            details: [],
          },
        })}
      />,
    );
    expect(screen.getByText("th_42")).toBeDefined();
    expect(
      screen.queryByRole("button", { name: /show all details/i }),
    ).toBeNull();
  });

  it("names the action it will stop asking about", () => {
    render(<ApprovalRequestCard data={card()} />);
    fireEvent.click(
      screen.getByRole("button", { name: /more approval options/i }),
    );
    expect(screen.getByText("Don't ask again to send an email")).toBeDefined();
  });

  it("shows how long ago the card was asked", () => {
    render(<ApprovalRequestCard data={card({ asked_at: askedAgo(172800) })} />);
    expect(screen.getByText("asked 2d ago")).toBeDefined();
  });

  it("asks in place before submitting a day-old approval", async () => {
    render(<ApprovalRequestCard data={card({ asked_at: askedAgo(259200) })} />);
    fireEvent.click(screen.getByRole("button", { name: /^approve$/i }));
    // Re-confirm appears; nothing submitted yet.
    expect(screen.getByText(/still want this/i)).toBeDefined();
    expect(chatApi.postApprovalDecision).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /yes, still/i }));
    await vi.waitFor(() =>
      expect(chatApi.postApprovalDecision).toHaveBeenCalledTimes(1),
    );
  });

  it("submits immediately on approve tap — no waiting room", async () => {
    render(<ApprovalRequestCard data={card({ asked_at: askedAgo(5) })} />);
    fireEvent.click(screen.getByRole("button", { name: /^approve$/i }));
    // No "Sending your approval" interstitial, no cancel button.
    expect(screen.queryByText(/sending your approval/i)).toBeNull();
    expect(screen.queryByRole("button", { name: /cancel/i })).toBeNull();
    await vi.waitFor(() =>
      expect(chatApi.postApprovalDecision).toHaveBeenCalledTimes(1),
    );
  });

  it("sends the note typed on the card with an approve, as the change to make", async () => {
    // Regression: the note was dropped on Approve, so the call ran as it stood.
    render(<ApprovalRequestCard data={card({ asked_at: askedAgo(5) })} />);
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "  change the subject to Q4  " },
    });
    fireEvent.click(screen.getByRole("button", { name: /^approve$/i }));
    await vi.waitFor(() =>
      expect(chatApi.postApprovalDecision).toHaveBeenCalledWith("ap_1", {
        decision: "approve",
        feedback: "change the subject to Q4",
        scope: "once",
      }),
    );
  });

  it("says an already-decided approval was decided and re-enables the card", async () => {
    vi.mocked(chatApi.postApprovalDecision)
      .mockReset()
      .mockResolvedValueOnce({ success: false, outcome: null });
    render(<ApprovalRequestCard data={card({ asked_at: askedAgo(5) })} />);
    fireEvent.click(screen.getByRole("button", { name: /^approve$/i }));
    await vi.waitFor(() =>
      expect(chatApi.postApprovalDecision).toHaveBeenCalledWith("ap_1", {
        decision: "approve",
        feedback: undefined,
        scope: "once",
      }),
    );
    await vi.waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "That approval was already decided",
      ),
    );
    await vi.waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: /^approve$/i })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
  });
});

describe("ApprovalRequestSection always-allow menu", () => {
  it("offers always-allow on a card the user can waive", () => {
    render(<ApprovalRequestCard data={card()} />);
    expect(
      screen.getByRole("button", { name: /more approval options/i }),
    ).toBeDefined();
  });

  it("hides always-allow on a card that asks every time", () => {
    render(<ApprovalRequestCard data={card({ always_asks: true })} />);
    expect(
      screen.queryByRole("button", { name: /more approval options/i }),
    ).toBeNull();
  });
});
