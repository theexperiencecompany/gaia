// @vitest-environment jsdom
import type { MouseEvent } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { handleClientChatLinkClick } from "@/features/chat/utils/chatNavigation";
import {
  buildChatPathname,
  extractConversationIdFromPath,
  isChatPathname,
} from "@/features/chat/utils/currentConversationId";

afterEach(() => {
  window.history.replaceState({}, "", "/");
  vi.restoreAllMocks();
});

describe("chat path helpers", () => {
  it("recognizes /c and /c/<id> with or without locale prefix", () => {
    expect(isChatPathname("/c")).toBe(true);
    expect(isChatPathname("/c/abc-123")).toBe(true);
    expect(isChatPathname("/en/c")).toBe(true);
    expect(isChatPathname("/en/c/abc-123")).toBe(true);
    expect(isChatPathname("/dashboard")).toBe(false);
    expect(isChatPathname("/en/dashboard")).toBe(false);
  });

  it("extracts safe conversation ids and rejects traversal segments", () => {
    expect(extractConversationIdFromPath("/c/conv_123")).toBe("conv_123");
    expect(extractConversationIdFromPath("/en/c/conv-456")).toBe("conv-456");
    expect(extractConversationIdFromPath("/c")).toBeUndefined();
    expect(extractConversationIdFromPath("/c/..")).toBeUndefined();
    expect(
      extractConversationIdFromPath("/dashboard/conv_123"),
    ).toBeUndefined();
  });

  it("preserves locale prefix when building target chat URLs", () => {
    expect(buildChatPathname("/en/c/old", "new-id")).toBe("/en/c/new-id");
    expect(buildChatPathname("/en/c/old", null)).toBe("/en/c");
    expect(buildChatPathname("/c/old", "new-id")).toBe("/c/new-id");
    expect(buildChatPathname("/c", "new-id")).toBe("/c/new-id");
  });
});

describe("handleClientChatLinkClick", () => {
  const makeEvent = (overrides: Partial<MouseEvent<HTMLElement>> = {}) =>
    ({
      defaultPrevented: false,
      button: 0,
      metaKey: false,
      ctrlKey: false,
      shiftKey: false,
      altKey: false,
      preventDefault: vi.fn(),
      ...overrides,
    }) as unknown as MouseEvent<HTMLElement>;

  it("switches chats via history.pushState when already on /c", () => {
    window.history.replaceState({}, "", "/en/c/conv-1");
    const pushSpy = vi.spyOn(window.history, "pushState");
    const event = makeEvent();

    expect(handleClientChatLinkClick(event, "conv-2")).toBe(true);
    expect(event.preventDefault).toHaveBeenCalledTimes(1);
    expect(pushSpy).toHaveBeenCalledWith(null, "", "/en/c/conv-2");
    expect(window.location.pathname).toBe("/en/c/conv-2");
  });

  it("does not intercept modifier clicks or non-chat routes", () => {
    window.history.replaceState({}, "", "/en/c/conv-1");
    const metaEvent = makeEvent({ metaKey: true });
    expect(handleClientChatLinkClick(metaEvent, "conv-2")).toBe(false);
    expect(metaEvent.preventDefault).not.toHaveBeenCalled();

    window.history.replaceState({}, "", "/en/dashboard");
    const dashEvent = makeEvent();
    expect(handleClientChatLinkClick(dashEvent, "conv-2")).toBe(false);
    expect(dashEvent.preventDefault).not.toHaveBeenCalled();
  });
});
