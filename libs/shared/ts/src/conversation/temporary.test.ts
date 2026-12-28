import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/apiError";
import {
  createTemporaryChats,
  type OpenTemporaryChat,
  TEMPORARY_CHAT_ENDED,
} from "./temporary";

const CHAT = "t1";
const ended = new ApiError("over", 410, {
  envelope: { message: "over", code: TEMPORARY_CHAT_ENDED },
});

function device(reopened: OpenTemporaryChat | null = null) {
  const saves: (OpenTemporaryChat | null)[] = [];
  const endOnServer = vi.fn(async () => undefined);
  const forget = vi.fn();
  const chats = createTemporaryChats({
    saved: { read: () => reopened, write: (chat) => void saves.push(chat) },
    endOnServer,
    forget,
  });
  return {
    ...chats,
    endOnServer,
    forget,
    saves,
    state: () => chats.useTemporaryChatStore.getState(),
  };
}

describe("a temporary chat", () => {
  let phone: ReturnType<typeof device>;
  beforeEach(() => {
    phone = device();
  });

  it("starts with memories off, and only when it was chosen", () => {
    expect(phone.begin("ordinary")).toBe(false);
    expect(phone.sendAs("ordinary")).toBeUndefined();

    phone.choose();
    expect(phone.begin(CHAT)).toBe(true);
    expect(phone.sendAs(CHAT)).toBe("without_memory");
    expect(phone.isTemporary(CHAT)).toBe(true);
    expect(phone.isTemporary("ordinary")).toBe(false);
  });

  it("opens itself until the server has it, then only continues", () => {
    phone.choose();
    phone.setUsesMemory(true);
    phone.begin(CHAT);
    expect(phone.sendAs(CHAT)).toBe("with_memory");
    phone.accepted(CHAT);
    expect(phone.sendAs(CHAT)).toBe("continue");
  });

  it("is dropped here and ended on the server when the user leaves, and never opens again", () => {
    phone.choose();
    phone.begin(CHAT);
    phone.accepted(CHAT);
    phone.end();

    expect(phone.state()).toEqual({ next: null, chat: null });
    expect(phone.forget).toHaveBeenCalledExactlyOnceWith(CHAT);
    expect(phone.endOnServer).toHaveBeenCalledExactlyOnceWith(CHAT);
    expect(phone.saves.at(-1)).toBeNull();
    // What was still queued must neither be saved nor open an ordinary chat.
    expect(phone.isTemporary(CHAT)).toBe(true);
    expect(phone.sendAs(CHAT)).toBe("continue");
  });

  it("is over once the server says so, and asks for no second ending", () => {
    phone.choose();
    phone.begin(CHAT);
    phone.refused(CHAT, new Error("offline"));
    expect(phone.state().chat?.isOver).toBe(false);
    phone.refused(CHAT, ended);
    expect(phone.state().chat?.isOver).toBe(true);
    phone.end();
    expect(phone.endOnServer).not.toHaveBeenCalled();
  });

  it("goes back to being chosen, memories and all, when its first message never opened it", () => {
    phone.choose();
    phone.setUsesMemory(true);
    phone.begin(CHAT);
    phone.abandon(CHAT);
    expect(phone.state()).toEqual({ next: "with_memory", chat: null });
  });

  it("comes back after a reload, still temporary", () => {
    const reloaded = device({
      id: CHAT,
      kind: "without_memory",
      isOnServer: true,
      isOver: false,
    });
    expect(reloaded.isTemporary(CHAT)).toBe(true);
    expect(reloaded.sendAs(CHAT)).toBe("continue");
  });
});
