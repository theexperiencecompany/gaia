import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OnboardingFlow } from "./components/OnboardingFlow";
import { ONBOARDING_PREVIEWS } from "./dev/onboarding-previews";
import { useFakePorts } from "./dev/useFakePorts";
import type { OnboardingPorts } from "./onboarding-ports.types";

const onFinished = vi.fn();

function Flow({ id, ports }: { id: string; ports: Partial<OnboardingPorts> }) {
  const preview = ONBOARDING_PREVIEWS.find((each) => each.id === id);
  if (!preview) throw new Error(`the ${id} preview is gone`);
  const made = useFakePorts(preview, () => undefined);
  return (
    <OnboardingFlow
      ports={{ ...made, onFinished, ...ports }}
      startsDressing={preview.isDressing}
    />
  );
}

/** Lets time go by in steps, so what each moment shows is drawn before the next. */
async function pass(ms: number) {
  for (let gone = 0; gone < ms; gone += 100)
    await act(() => vi.advanceTimersByTimeAsync(100));
}

async function open(id: string, ports: Partial<OnboardingPorts> = {}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Flow id={id} ports={ports} />
    </QueryClientProvider>,
  );
  await pass(100);
}

async function tap(testID: string, thenMs = 1_000) {
  await act(async () => {
    fireEvent.click(screen.getByTestId(testID));
  });
  await pass(thenMs);
}

const isThere = (testID: string) => screen.queryByTestId(testID) !== null;

beforeEach(() => {
  vi.useFakeTimers();
  onFinished.mockClear();
});
afterEach(() => vi.useRealTimers());

describe("the way through", () => {
  it("goes from hello to the first chat, and saves what they said on the way", async () => {
    const save = vi.fn(async () => undefined);
    await open("all", {
      save,
      plan: { state: "active", check: async () => undefined },
    });
    await tap("onboarding-hello");
    await tap("option-founder");
    await tap("option-founder_team_updates");
    await tap("option-inbox");
    await tap("onboarding-continue");
    await tap("option-friend");
    expect(save).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        profession: "founder",
        needs: ["founder_team_updates", "inbox"],
        heard_from: "friend",
      }),
    );
    await tap("onboarding-keep-default");
    await tap("onboarding-inbox-later");
    await tap("onboarding-reach-no", 3_000);
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it("has everything of the first screen there at once", async () => {
    await open("hello");
    expect(screen.getByText("Hi Ada, I'm GAIA")).toBeTruthy();
    expect(isThere("onboarding-hello")).toBe(true);
  });

  it("opens where they left off", async () => {
    await open("source");
    expect(isThere("option-friend")).toBe(true);
    expect(isThere("onboarding-hello")).toBe(false);
  });

  it("goes back to the question before with its answers still picked", async () => {
    await open("source");
    await tap("onboarding-back");
    expect(screen.getByTestId("main-button-detail").textContent).toBe("2 of 3");
  });

  it("refuses a fourth pick, and lets one go for it", async () => {
    await open("needs-full");
    await tap("option-tools");
    expect(screen.getByTestId("main-button-detail").textContent).toBe("3 of 3");
    await tap("option-inbox");
    expect(screen.getByTestId("main-button-detail").textContent).toBe("2 of 3");
  });
});

describe("the inbox", () => {
  it("goes on only once Gmail is connected, or when they leave it for later", async () => {
    await open("inbox");
    await tap("onboarding-inbox-continue");
    expect(isThere("onboarding-connect-gmail")).toBe(true);
    await tap("onboarding-connect-gmail", 2_000);
    expect(isThere("onboarding-inbox-later")).toBe(false);
    await tap("onboarding-inbox-continue");
    expect(isThere("onboarding-connect-gmail")).toBe(false);
  });

  it("says when connecting failed, and can be tried again", async () => {
    await open("inbox-failed");
    await tap("onboarding-connect-gmail", 2_000);
    expect(screen.getByText(/Gmail didn't connect/)).toBeTruthy();
    expect(isThere("onboarding-inbox-later")).toBe(true);
  });

  it.each(["inbox", "inbox-failed", "inbox-closed"])(
    "leads on to the first chat from %s without Gmail",
    async (id) => {
      await open(id);
      if (id !== "inbox") await tap("onboarding-connect-gmail", 2_000);
      await tap("onboarding-inbox-later");
      if (id === "inbox") await tap("onboarding-reach-no");
      await pass(3_000);
      expect(onFinished).toHaveBeenCalledOnce();
    },
  );

  it("goes on from the sign-in's own answer while the list is still behind", async () => {
    await open("inbox", {
      inbox: { isConnected: false, connect: async () => "connected" },
    });
    await tap("onboarding-connect-gmail");
    await tap("onboarding-inbox-continue");
    expect(isThere("onboarding-reach-yes")).toBe(true);
  });
});

describe("their own GAIA", () => {
  it("keeps the plain one in one tap", async () => {
    const saveMascot = vi.fn(async () => undefined);
    await open("customise", { saveMascot });
    await tap("onboarding-keep-default");
    expect(saveMascot).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ name: "GAIA", skin: "gaia" }),
    );
    expect(isThere("onboarding-customise")).toBe(false);
  });

  it("wears each pick at once, says what it is, and keeps it all with its name", async () => {
    const saveMascot = vi.fn(async () => undefined);
    await open("customise", { saveMascot });
    await tap("onboarding-customise");
    const picked = () => screen.getByTestId("wardrobe-picked").textContent;
    await tap("skin-koi-pond");
    expect(picked()).toBe("Koi pond");
    await tap("wardrobe-accessories");
    expect(picked()).toBe("No hat");
    await tap("headwear-straw-hat");
    expect(picked()).toBe("Straw hat");
    fireEvent.change(screen.getByTestId("wardrobe-name"), {
      target: { value: " Moss " },
    });
    await tap("wardrobe-done");
    expect(saveMascot).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        name: "Moss",
        skin: "koi-pond",
        headwear: "straw-hat",
      }),
    );
  });

  it("leaves it as it was when they close the wardrobe", async () => {
    const saveMascot = vi.fn(async () => undefined);
    await open("wardrobe", { saveMascot });
    await tap("skin-violet");
    await tap("wardrobe-close");
    await tap("onboarding-keep-default");
    expect(saveMascot).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ skin: "gaia" }),
    );
  });

  it("cannot be kept without a name", async () => {
    const saveMascot = vi.fn(async () => undefined);
    await open("wardrobe", { saveMascot });
    fireEvent.change(screen.getByTestId("wardrobe-name"), {
      target: { value: "  " },
    });
    await tap("wardrobe-done");
    expect(saveMascot).not.toHaveBeenCalled();
  });
});

describe("the plans", () => {
  it("buys the plan that is picked, and goes on once it is paid", async () => {
    await open("plan");
    expect(document.body.textContent).toContain("GAIA Pro");
    // The first of what this person picked.
    expect(screen.getByText("Your inbox, handled")).toBeTruthy();
    expect(screen.getByTestId("plan-includes").textContent).toBe(
      "Research, bookings, spreadsheets, emails, that job you hate every week.",
    );
    await tap("plan-monthly");
    expect(screen.getByText("Renews monthly")).toBeTruthy();
    await tap("onboarding-buy", 3_000);
    expect(isThere("onboarding-buy")).toBe(false);
    // Paid for, so Gmail can be connected; notifications are after it.
    expect(isThere("onboarding-connect-gmail")).toBe(true);
    await tap("onboarding-inbox-later");
    expect(isThere("onboarding-reach-yes")).toBe(true);
  });

  it("says nothing was charged when buying fails, and can be tried again", async () => {
    await open("plan-fails");
    await tap("onboarding-buy", 2_000);
    expect(screen.getByText(/You haven't been charged/)).toBeTruthy();
    expect(isThere("onboarding-buy")).toBe(true);
  });

  it("celebrates only once GAIA says it is paid", async () => {
    await open("plan");
    await tap("onboarding-buy", 1_000);
    expect(isThere("purchase-confirming")).toBe(true);
    expect(isThere("onboarding-paid")).toBe(false);
    await pass(600);
    expect(isThere("onboarding-paid")).toBe(true);
  });

  it("lets them leave a purchase that waits for approval, back to the plans", async () => {
    await open("plan-waiting");
    await tap("onboarding-buy", 1_000);
    expect(screen.getByText("Waiting for approval")).toBeTruthy();
    expect(isThere("onboarding-paid")).toBe(false);
    await tap("purchase-action");
    expect(isThere("purchase-waiting")).toBe(false);
    expect(isThere("onboarding-buy")).toBe(true);
  });

  it("has no buy button until the prices are there", async () => {
    await open("plan-prices");
    expect(isThere("plans-loading")).toBe(true);
    expect(isThere("onboarding-buy")).toBe(false);
  });

  it("says when the plans can't be loaded, and loads them on another try", async () => {
    await open("plan-unreachable");
    expect(screen.getByText(/couldn't load the plans/)).toBeTruthy();
    expect(isThere("onboarding-buy")).toBe(false);
    await tap("onboarding-plans-retry");
    expect(isThere("onboarding-buy")).toBe(true);
    expect(isThere("onboarding-plans-retry")).toBe(false);
  });

  it.each([
    ["plan", true],
    ["plan-prices", false],
    ["plan-elsewhere", false],
  ])("counts %s as reaching the paywall: %s", async (id, isReached) => {
    const report = vi.fn(async () => undefined);
    await open(id, { report });
    const steps = report.mock.calls.flat();
    expect(steps.includes("paywall_reached" as never)).toBe(isReached);
  });

  it("sells nothing where there is nothing to buy", async () => {
    await open("plan-elsewhere");
    expect(isThere("onboarding-buy")).toBe(false);
    expect(isThere("onboarding-check-plan")).toBe(true);
  });
});

describe("notifications", () => {
  const reach = (answers: Partial<OnboardingPorts["reach"]>) => ({
    canAsk: vi.fn(async () => true),
    accept: vi.fn(async () => undefined),
    decline: vi.fn(async () => undefined),
    ...answers,
  });

  it("opens the system's prompt on yes, then the first chat", async () => {
    const port = reach({});
    await open("reach", { reach: port });
    await tap("onboarding-reach-yes", 3_000);
    expect(port.accept).toHaveBeenCalledOnce();
    expect(port.decline).not.toHaveBeenCalled();
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it("waits while they look at the system's prompt, and cannot be answered twice", async () => {
    const port = reach({
      accept: vi.fn(() => new Promise<void>(() => undefined)),
    });
    await open("reach", { reach: port });
    await tap("onboarding-reach-yes", 3_000);
    expect(isThere("onboarding-reach-yes")).toBe(false);
    expect(isThere("onboarding-reach-no")).toBe(false);
    expect(onFinished).not.toHaveBeenCalled();
  });

  it("goes on to the first chat when this phone could not be registered", async () => {
    await open("reach", {
      reach: reach({ accept: () => Promise.reject(new Error("offline")) }),
    });
    await tap("onboarding-reach-yes", 3_000);
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it.each([
    ["the system would not ask", async () => false],
    ["the phone cannot tell", () => Promise.reject(new Error("no module"))],
  ])("is skipped, and nothing recorded, when %s", async (_why, canAsk) => {
    const port = reach({ canAsk });
    await open("reach", { reach: port });
    await pass(3_000);
    expect(onFinished).toHaveBeenCalledOnce();
    expect(port.accept).not.toHaveBeenCalled();
    expect(port.decline).not.toHaveBeenCalled();
  });
});

describe("when the server fails", () => {
  it("asks for the first chat once, and again only when they say so", async () => {
    const complete = vi.fn(() => Promise.reject(new Error("down")));
    await open("chat", { complete });
    await pass(10_000);
    expect(complete).toHaveBeenCalledOnce();
    await tap("onboarding-finish", 3_000);
    expect(complete).toHaveBeenCalledTimes(2);
  });

  it("holds the plan until the answers are saved, and saves again on a tap", async () => {
    await open("save-failed");
    await pass(2_000);
    await tap("onboarding-save-retry", 3_000);
    expect(isThere("onboarding-save-retry")).toBe(false);
    expect(isThere("onboarding-check-plan")).toBe(true);
  });
});
