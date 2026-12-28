import { expect, it, vi } from "vitest";
import { useSessionStore } from "@/lib/session";

const phone = vi.hoisted(() => ({
  isLocked: true,
  currentState: "background",
  listeners: [] as ((state: string) => void)[],
}));
const clearChats = vi.hoisted(() => vi.fn());
vi.mock("react-native", () => ({
  AppState: {
    get currentState() {
      return phone.currentState;
    },
    addEventListener: (_: string, listener: (state: string) => void) => {
      phone.listeners.push(listener);
      return { remove: () => undefined };
    },
  },
}));
vi.mock("expo-secure-store", () => ({
  getItemAsync: async () => {
    if (phone.isLocked) throw new Error("User interaction is not allowed.");
    return JSON.stringify({
      origin: "https://gaia.test",
      token: "gmd_1",
      user: { id: "u1", email: "maya@example.com", name: "Maya" },
    });
  },
  setItemAsync: async () => undefined,
  deleteItemAsync: async () => undefined,
}));
vi.mock("expo-web-browser", () => ({
  maybeCompleteAuthSession: () => undefined,
}));
vi.mock("expo-linking", () => ({}));
vi.mock("@/lib/api", () => ({ ApiError: class extends Error {} }));
vi.mock("@/lib/constants", () => ({}));
vi.mock("@/lib/device-info", () => ({}));
vi.mock("@/lib/query-client", () => ({
  queryClient: { clear: () => undefined },
}));
vi.mock("@/features/chat/chat-stores", () => ({
  clearChats,
  useTemporaryChatStore: { subscribe: () => () => undefined },
}));
vi.mock("./qr-payload", () => ({}));
vi.mock("./auth-api", () => ({ fetchMe: async () => ({ id: "u1" }) }));
vi.mock("./owed-sign-outs", () => ({ settleSignOuts: async () => true }));

const { restoreSession } = await import("./auth-store");

// iOS keeps the saved sign-in from an app started behind a locked screen, which used to read as signed out.
it("waits for the phone to be unlocked, and keeps the person's chats", async () => {
  const restored = restoreSession();
  await vi.waitFor(() => expect(phone.listeners).toHaveLength(1));
  expect(useSessionStore.getState().status).toBe("loading");
  expect(clearChats).not.toHaveBeenCalled();

  phone.isLocked = false;
  phone.currentState = "active";
  phone.listeners[0]("active");
  await restored;
  expect(useSessionStore.getState().status).toBe("signedIn");
  expect(clearChats).not.toHaveBeenCalled();
});
