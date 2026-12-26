import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { Session } from "@/lib/session";
import { settings } from "../../../test/phone";

const TEST_SERVER = "https://test.gaia.test";
vi.stubEnv("EXPO_PUBLIC_TEST_SERVER_URL", TEST_SERVER);

const apple = vi.hoisted(() => ({
  initConnection: async () => true,
  requestPurchase: vi.fn(async () => null),
  getAvailablePurchases: vi.fn(async () => []),
}));
vi.mock("expo-iap", () => apple);

const pick = vi.hoisted(() => ({ label: "" }));
vi.mock("@/components/card-kit/show-actions", () => ({
  // As iPhone does it: the sheet closes first, then what was picked is told.
  showActions: vi.fn(
    (
      actions: { label: string; onPress: () => void }[],
      onClose: () => void,
    ) => {
      onClose();
      actions.find(({ label }) => label === pick.label)?.onPress();
    },
  ),
}));

const recorded: string[] = [];
const server = vi.fn<typeof fetch>(async (url, request) => {
  const path = String(url).split("/api/v1")[1];
  const body = JSON.parse(String(request?.body ?? "null"));
  if (path === "/payments/apple/prepare")
    return Response.json({ product_id: "pro", account_token: "ada" });
  if (path === "/dev/store/purchases")
    return Response.json({
      id: "7",
      signed: `signed for ${body.account_token}`,
    });
  if (path === "/payments/apple/transactions") {
    recorded.push(body.signed_transaction);
    return Response.json({ outcome: "active", other_account: null });
  }
  return Response.json([]);
});

/** The app as iOS starts it: nothing in memory, only what the phone kept. */
async function openApp(origin = TEST_SERVER) {
  vi.resetModules();
  const { useSessionStore } = await import("@/lib/session");
  const session: Session = {
    origin,
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  };
  useSessionStore.getState().setSession(session);
  const { purchaseDesk } = await import("./purchases");
  return {
    phase: () => purchaseDesk.usePurchase.getState().phase,
    settle: purchaseDesk.settleUnfinished,
    subscribe: (label: string) => {
      pick.label = label;
      return purchaseDesk.buy("monthly", "mobile_settings");
    },
  };
}

// The first load compiles all of it, which is no part of what a test waits for.
beforeAll(() => import("./purchases"), 120_000);
beforeEach(() => {
  recorded.length = 0;
  vi.stubGlobal("fetch", server);
  vi.spyOn(console, "warn").mockReturnValue();
  settings.clear();
});

describe("a test person's Subscribe", () => {
  it.each([
    ["Pay", { name: "done" }, 1],
    ["Cancel", { name: "idle" }, 0],
    ["Declined", { name: "failed", reason: "store" }, 0],
    ["Needs approval", { name: "waiting" }, 0],
    ["Paid, but GAIA unreachable", { name: "unconfirmed" }, 0],
  ])("ends as the real one would: %s", async (label, phase, reports) => {
    const app = await openApp();
    await app.subscribe(label);
    expect(app.phase()).toEqual(phase);
    expect(recorded).toHaveLength(reports);
    expect(apple.requestPurchase).not.toHaveBeenCalled();
  });

  it("is confirmed on the next try when GAIA was unreachable, and only once", async () => {
    const app = await openApp();
    await app.subscribe("Paid, but GAIA unreachable");
    await app.settle();
    expect(app.phase()).toEqual({ name: "done" });
    await app.settle();
    expect(recorded).toEqual(["signed for ada"]);
  });

  it("is confirmed after the app was closed before GAIA could be reached", async () => {
    await (await openApp()).subscribe("Paid, but GAIA unreachable");
    await (await openApp()).settle();
    expect(recorded).toEqual(["signed for ada"]);
  });
});

it("never opens for a real person, whose Subscribe is Apple's", async () => {
  const { showActions } = await import("@/components/card-kit/show-actions");
  vi.mocked(showActions).mockClear();
  const app = await openApp("https://api.heygaia.io");
  await app.subscribe("Pay");
  expect(apple.requestPurchase).toHaveBeenCalledOnce();
  expect(showActions).not.toHaveBeenCalled();
  expect(server.mock.calls.map(([url]) => String(url)).join()).not.toContain(
    "heygaia.io/api/v1/dev",
  );
});
