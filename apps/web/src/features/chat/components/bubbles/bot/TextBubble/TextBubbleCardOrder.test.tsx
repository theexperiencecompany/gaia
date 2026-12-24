// @vitest-environment jsdom

import type { TimelineToolCard } from "@shared/api/generated";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ChatBubbleBotProps } from "@/types/features/chatBubbleTypes";

import TextBubble from ".";

vi.mock("next/navigation", () => ({
  useParams: () => ({}),
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("./ToolRenderers", () => ({
  getTypedData: (card: TimelineToolCard) => card.data,
}));
vi.mock("@shared/cards/renderers", () => ({
  renderToolCard: (toolName: string) => <div data-testid={toolName} />,
}));

const card = (tool_name: string, after_text = false) => ({
  key: tool_name,
  after_text,
  card: {
    tool_name,
    data: {},
    timestamp: "2026-10-14T00:00:00Z",
  } as unknown as TimelineToolCard,
});

function follows(first: HTMLElement, second: HTMLElement): boolean {
  return !!(
    first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING
  );
}

describe("a connect card the reply introduces", () => {
  it("renders after the reply text, while other cards still lead it", () => {
    const props = {
      message_id: "bot-1",
      text: "Getting you the connect card now",
      bubbles: ["Getting you the connect card now"],
      timeline: {
        steps: [],
        cards: [
          card("integration_connection_required", true),
          card("email_thread_data"),
        ],
        progress: null,
      },
    } as unknown as ChatBubbleBotProps;

    render(<TextBubble {...props} />);

    const reply = screen.getByText("Getting you the connect card now");
    expect(follows(screen.getByTestId("email_thread_data"), reply)).toBe(true);
    expect(
      follows(reply, screen.getByTestId("integration_connection_required")),
    ).toBe(true);
  });
});
