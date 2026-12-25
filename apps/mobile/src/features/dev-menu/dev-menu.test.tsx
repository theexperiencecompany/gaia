import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { keychain } from "../../../test/phone";
import { useRoute } from "../../../test/router";

const phone = vi.hoisted(() => {
  process.env.EXPO_PUBLIC_TEST_SERVER_URL = "https://gaia.test";
  return {
    items: [] as { name: string; callback: () => void }[],
    signIn: undefined as unknown as ReturnType<typeof vi.fn>,
  };
});
phone.signIn = vi.fn();
vi.mock("expo-dev-client", () => ({
  registerDevMenuItems: async (items: typeof phone.items) => {
    phone.items = items;
  },
}));
vi.mock("@/features/test-people/people", async (original) => ({
  ...(await original<object>()),
  signInAsTestPerson: phone.signIn,
}));
const { DevMenuItems } = await import("./DevMenuItems");

const tap = (name: string) =>
  phone.items.find((item) => item.name === name)?.callback();
const path = () => useRoute.getState().path;

beforeEach(() => {
  phone.items = [];
  phone.signIn.mockReset().mockResolvedValue({});
  useRoute.getState().go("/settings");
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("starts onboarding as someone brand new in one tap", async () => {
  render(<DevMenuItems />);
  tap("Start onboarding as a new person");
  expect(phone.signIn).toHaveBeenCalledWith("new", { startOver: true });
  await waitFor(() => expect(path()).toBe("/"));
});

it("stays where it is when the test server cannot be reached", async () => {
  phone.signIn.mockRejectedValue(new Error("Is Tailscale on?"));
  render(<DevMenuItems />);
  tap("Start onboarding as a new person");
  await waitFor(() => expect(phone.signIn).toHaveBeenCalled());
  expect(path()).toBe("/settings");
});

it("opens the opening", () => {
  render(<DevMenuItems />);
  tap("Play the opening");
  expect(path()).toBe("/dev/first-launch");
});

it("switches the app to light, and remembers it", async () => {
  render(<DevMenuItems />);
  tap("Switch light and dark");
  await waitFor(() =>
    expect(keychain.get("gaia.mobile.theme.v1")).toBe("light"),
  );
});

it("adds nothing in the released app", () => {
  vi.stubGlobal("__DEV__", false);
  render(<DevMenuItems />);
  expect(phone.items).toEqual([]);
});
