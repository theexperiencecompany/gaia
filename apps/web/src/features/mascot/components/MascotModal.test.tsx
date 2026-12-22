// @vitest-environment jsdom
import type { Mascot } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { mascotApi } from "@/features/mascot/api/mascotApi";
import { useMascotStore } from "@/stores/mascotStore";
import { MascotModal } from "./MascotModal";

const path = vi.hoisted(() => ({ now: "/c" }));
vi.mock("next/navigation", () => ({
  usePathname: () => path.now,
  useRouter: () => ({ push: vi.fn() }),
}));

const MOMO: Mascot = { name: "Momo", skin: "samurai", eye_style: "smooth" };
let client: QueryClient;

/** Open the app as a user whose onboarding is done (or not), with the GAIA they saved. */
function openApp(user: { completed: boolean; mascot?: Mascot }) {
  client = new QueryClient();
  client.setQueryData(CURRENT_USER_QUERY_KEY, {
    onboarding: { completed: user.completed },
    mascot: user.mascot,
  });
  render(
    <QueryClientProvider client={client}>
      <MascotModal />
    </QueryClientProvider>,
  );
}
const savedMascot = () =>
  client.getQueryData<{ mascot?: Mascot }>(CURRENT_USER_QUERY_KEY)?.mascot;

beforeEach(() => {
  // jsdom animates nothing; the tabs ask what is running.
  Element.prototype.getAnimations ??= () => [];
  path.now = "/c";
  vi.spyOn(mascotApi, "save").mockImplementation(async (mascot) => mascot);
});
afterEach(() => {
  cleanup();
  act(() => useMascotStore.getState().closeCustomiser());
  vi.restoreAllMocks();
});

it("introduces a user to their GAIA in the first chat after onboarding", async () => {
  openApp({ completed: true });
  expect(await screen.findByText("Meet your GAIA")).toBeDefined();
});

it.each([
  ["onboarding is not finished", { completed: false }, "/c"],
  ["they have met it", { completed: true, mascot: MOMO }, "/c"],
  ["they are not in a chat", { completed: true }, "/settings/account"],
])("stays closed while %s", (_when, user, at) => {
  path.now = at;
  openApp(user);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("saves the name and look they give it, and closes", async () => {
  openApp({ completed: true });
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "  Momo " },
  });
  fireEvent.click(screen.getByText("Styles"));
  fireEvent.click(screen.getByLabelText("Samurai"));
  fireEvent.click(screen.getByRole("tab", { name: "Hats" }));
  fireEvent.click(screen.getByLabelText("Crown"));
  fireEvent.click(screen.getByText("Save"));

  await waitFor(() =>
    expect(savedMascot()).toMatchObject({ ...MOMO, headwear: "crown" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("keeps the plain GAIA when they skip, so it never asks again", async () => {
  openApp({ completed: true });
  fireEvent.click(await screen.findByText("Skip for now"));

  await waitFor(() =>
    expect(savedMascot()).toMatchObject({ name: "GAIA", skin: "gaia" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("cannot be saved without a name", async () => {
  openApp({ completed: true });
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "   " },
  });
  fireEvent.click(screen.getByText("Save"));
  expect(mascotApi.save).not.toHaveBeenCalled();
});

it("takes off what is already worn on a second press", async () => {
  openApp({ completed: true, mascot: { ...MOMO, headwear: "crown" } });
  act(() => useMascotStore.getState().openCustomiser());
  fireEvent.click(await screen.findByRole("tab", { name: "Hats" }));
  fireEvent.click(screen.getByLabelText("Crown"));
  fireEvent.click(screen.getByText("Save"));

  await waitFor(() => expect(savedMascot()?.headwear).toBeNull());
});

it("puts the old look back when saving fails", async () => {
  vi.mocked(mascotApi.save).mockRejectedValue(new Error("offline"));
  openApp({ completed: true, mascot: MOMO });
  act(() => useMascotStore.getState().openCustomiser());
  fireEvent.click(await screen.findByText("Nature"));
  fireEvent.click(screen.getByLabelText("Koi pond"));
  fireEvent.click(screen.getByText("Save"));

  await waitFor(() => expect(mascotApi.save).toHaveBeenCalled());
  await waitFor(() => expect(savedMascot()).toEqual(MOMO));
});
