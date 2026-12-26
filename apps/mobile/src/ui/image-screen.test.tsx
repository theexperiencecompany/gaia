import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ImageScreen from "@/app/image";

const statusBar = vi.hoisted(() => vi.fn(() => null));
vi.mock("expo-status-bar", () => ({ StatusBar: statusBar }));
vi.mock("expo-router", () => ({
  useRouter: () => ({ back: () => undefined }),
  useLocalSearchParams: () => ({ url: "https://example.com/a.png" }),
}));

it("keeps the clock and battery light over the black behind a picture", () => {
  render(<ImageScreen />);
  expect(statusBar).toHaveBeenCalledWith({ style: "light" }, undefined);
});
