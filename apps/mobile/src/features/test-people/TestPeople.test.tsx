import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";
import { keychain } from "../../../test/phone";

const TEST_SERVER = "https://test.gaia.test";
vi.stubEnv("EXPO_PUBLIC_TEST_SERVER_URL", `${TEST_SERVER}/`);
const said = vi.hoisted(() => vi.fn());
vi.mock("sonner-native", () => ({ toast: { error: said } }));

const answer = vi.fn<typeof fetch>();

// The first load compiles all of it, which is no part of what a test waits for.
beforeAll(async () => {
  await import("./TestPeople");
  await import("./ServerMark");
}, 120_000);
beforeEach(async () => {
  keychain.clear();
  answer.mockReset();
  vi.stubGlobal("fetch", answer);
  vi.resetModules();
  const { TestPeople } = await import("./TestPeople");
  const { ServerMark } = await import("./ServerMark");
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TestPeople />
      <ServerMark />
    </QueryClientProvider>,
  );
});

it.each([
  ["test-person-ended", false],
  ["start-over-ended", true],
])(
  "signs in with one tap on %s, on the test server",
  async (tapped, startOver) => {
    answer.mockResolvedValue(
      Response.json({
        token: "gmd_eddie",
        user: { user_id: "e1", name: "Eddie Ended", email: "e@example.test" },
      }),
    );
    fireEvent.click(screen.getByTestId(tapped));

    expect(await screen.findByText("TEST SERVER")).toBeTruthy();
    const [url, request] = answer.mock.calls[0];
    expect(url).toBe(`${TEST_SERVER}/api/v1/dev/personas/ended/sign-in`);
    expect(JSON.parse(String(request?.body)).start_over).toBe(startOver);
    // Kept, so the next launch is still theirs and still on the test server.
    expect([...keychain.values()].join()).toContain(
      `"origin":"${TEST_SERVER}","token":"gmd_eddie"`,
    );
  },
);

it("says what to do when the test server cannot be reached", async () => {
  answer.mockRejectedValue(new TypeError("Network request failed"));
  fireEvent.click(screen.getByTestId("test-person-new"));
  await waitFor(() => expect(said).toHaveBeenCalled());
  expect(said.mock.calls[0][0]).toContain("Is Tailscale on");
  expect(keychain.has("gaia.mobile.session.v1")).toBe(false);
});
