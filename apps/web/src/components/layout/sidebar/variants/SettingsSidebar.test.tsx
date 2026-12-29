// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const router = { push: vi.fn(), prefetch: vi.fn() };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/settings/account",
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => undefined,
}));
vi.mock("@/features/settings/hooks/useSetupStatus", () => ({
  useDeployment: () => ({ bills: true }),
}));
vi.mock("@/hooks/useElectron", () => ({
  useElectron: () => ({ isElectron: false }),
}));
const preloadCustomiser = vi.hoisted(() => vi.fn());
vi.mock("@/features/mascot/lib/customiserCode", () => ({ preloadCustomiser }));

import SettingsSidebar from "./SettingsSidebar";

const entry = (name: RegExp) => screen.getByRole("link", { name });

beforeEach(() => {
  vi.clearAllMocks();
  render(<SettingsSidebar />);
});

it("loads nothing for somebody who only passes the other entries", () => {
  for (const name of [/^Account/, /^Notifications/])
    act(() => entry(name).focus());

  expect(preloadCustomiser).not.toHaveBeenCalled();
});

it.each([
  ["reached by keyboard", (link: HTMLElement) => act(() => link.focus())],
  ["pointed at", (link: HTMLElement) => fireEvent.mouseEnter(link)],
])("gets Your GAIA ready when it is %s", (_how, reach) => {
  const link = entry(/Your GAIA/);
  expect(link.getAttribute("href")).toBe("/settings/gaia");
  reach(link);

  expect(preloadCustomiser).toHaveBeenCalled();
});
