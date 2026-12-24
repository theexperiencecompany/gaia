import type { Screen } from "e2e";
import {
  test as base,
  createAccount,
  createQrCode,
  describe,
  expect,
  type MobileAccount,
  onboardingOf,
  removeAccount,
  scanCode,
} from "./support/fixtures";

const test = base.extend<{ newcomer: MobileAccount }>({
  newcomer: async ({ request }, use) => {
    const account = await createAccount(request, {
      conversations: 0,
      isNew: true,
      name: "Ada Lovelace",
    });
    try {
      await use(account);
    } finally {
      await removeAccount(request, account);
    }
  },
});

/** Presses the keyboard's own keys: the box and the keyboard have lost each other before. */
async function pressKeys(screen: Screen, word: string): Promise<void> {
  for (const letter of word)
    await screen.getByText(letter, { exact: true }).tap();
}

/** The welcome has faded out, so what is under it can be tapped. */
async function askedTheFirst(screen: Screen): Promise<void> {
  await screen.getByTestId("option-other").waitFor();
  await screen.getByTestId("onboarding-intro").waitFor({ state: "detached" });
}

async function answerTheFirstTwo(screen: Screen): Promise<void> {
  await askedTheFirst(screen);
  await screen.getByTestId("option-other").tap();
  // The keyboard starts with a capital and goes on without.
  await pressKeys(screen, "Baker");
  await screen.getByTestId("onboarding-own-words-send").tap();
  await screen.getByTestId("option-inbox").tap();
  await screen.getByTestId("onboarding-continue").tap();
  await screen.getByTestId("option-friend").waitFor();
}

test.beforeEach(async ({ app, device, screen }) => {
  await device.setAppearance("dark");
  await device.clearKeychain();
  await app.clearState();
  await app.open();
  await screen.getByTestId("login-wordmark").waitFor();
});

describe("onboarding", () => {
  test("takes someone new to their first chat, with their answers saved", async ({
    device,
    newcomer,
    request,
    screen,
  }) => {
    await scanCode(device, screen, await createQrCode(request, newcomer));
    await answerTheFirstTwo(screen);
    await screen.getByTestId("option-friend").tap();
    await screen.getByTestId("onboarding-finish").tap();

    await expect(screen.getByTestId("chat-screen")).toBeVisible();
    await expect(screen.getByTestId("chat-title")).toHaveText(
      "Getting started",
    );
    const { completed, preferences } = await onboardingOf(request, newcomer);
    expect(completed).toBe(true);
    expect(preferences.profession).toBe("Baker");
    expect(preferences.needs).toEqual(["inbox"]);
    expect(preferences.heard_from).toBe("friend");
  });

  test("comes back to the same question, answers kept, after the app is closed", async ({
    app,
    device,
    newcomer,
    request,
    screen,
  }) => {
    await scanCode(device, screen, await createQrCode(request, newcomer));
    await answerTheFirstTwo(screen);
    await device.closeApp();
    await app.open();

    await screen.getByTestId("option-friend").tap();
    await expect(screen.getByTestId("onboarding-finish")).toBeVisible();
    await expect(screen.getByText("Inbox out of control")).toBeVisible();
    expect((await onboardingOf(request, newcomer)).preferences.needs).toEqual([
      "inbox",
    ]);
  });

  test("is never shown to someone who already has chats", async ({
    device,
    request,
    screen,
  }) => {
    const veteran = await createAccount(request, { isNew: true });
    try {
      await scanCode(device, screen, await createQrCode(request, veteran));
      await expect(screen.getByTestId("chat-screen")).toBeVisible();
      await expect(screen.getByTestId("onboarding-screen")).toHaveCount(0);
    } finally {
      await removeAccount(request, veteran);
    }
  });

  test("starts from the first question for the next person on the same phone", async ({
    device,
    newcomer,
    request,
    screen,
  }) => {
    const next = await createAccount(request, {
      conversations: 0,
      isNew: true,
      name: "Grace Hopper",
    });
    try {
      await scanCode(device, screen, await createQrCode(request, newcomer));
      await answerTheFirstTwo(screen);
      await screen.getByLabel("More").tap();
      await screen.getByText("Sign out").tap();
      await screen.getByTestId("login-wordmark").waitFor();

      await scanCode(device, screen, await createQrCode(request, next));
      await screen.getByTestId("option-other").waitFor();
      await expect(
        screen.getByText("Hey Grace!", { exact: false }),
      ).toBeVisible();
      await expect(screen.getByText("Baker", { exact: false })).toHaveCount(0);
      await expect(screen.getByText("Ada", { exact: false })).toHaveCount(0);
    } finally {
      await removeAccount(request, next);
    }
  });
});
