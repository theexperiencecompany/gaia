import {
  createQrCode,
  describe,
  expect,
  qrDeepLink,
  test as signedOut,
} from "./support/fixtures";
import { openTestStore } from "./support/test-store";

/** Someone with no plan, signed in on the phone. The API needs APPLE_APP_ID set to sell in the test store. */
const test = signedOut.extend<{ signIn: () => Promise<void> }>({
  signIn: async ({ account, app, device, request, screen }, use) => {
    await use(async () => {
      await device.setAppearance("dark");
      await device.clearKeychain();
      await app.clearState();
      await app.open();
      const code = await createQrCode(request, account);
      await device.openLink(qrDeepLink(code));
      await screen
        .getByRole("button", "Open")
        .tap({ timeout: 2_000 })
        .catch(() => undefined);
      await expect(screen.getByTestId("chat-screen")).toBeVisible();
    });
  },
});

test.use({ hasPro: false });

describe("Getting GAIA Pro on the phone", () => {
  test("a message sent without Pro comes back to the composer, and buying a plan lets it through", async ({
    signIn,
    screen,
  }) => {
    openTestStore();
    await signIn();
    await expect(screen.getByTestId("plan-notice")).toBeVisible();

    const input = screen.getByTestId("composer-input");
    await input.tap();
    await input.fill("[[say:You can chat now.]]");
    await screen.getByTestId("composer-send-button").tap();
    await expect(input).toHaveValue("[[say:You can chat now.]]");

    await screen.getByRole("button", "See plans").tap();
    await expect(screen.getByText("$33.99 a month")).toBeVisible();
    await screen.getByTestId("plan-yearly").tap();
    await screen.getByText("Subscribe for $339.99 a year").tap();
    await expect(screen.getByText("You're all set.")).toBeVisible();
    await screen.getByRole("button", "Done").tap();

    await expect(screen.getByTestId("plan-notice")).toBeHidden();
    await screen.getByTestId("composer-send-button").tap();
    await expect(screen.getByText("You can chat now.")).toBeVisible();
  });

  test("a purchase that needs approval says so and turns nothing on", async ({
    signIn,
    screen,
  }) => {
    openTestStore({ needsApproval: true });
    await signIn();
    await screen.getByRole("button", "See plans").tap();
    await screen.getByText("Subscribe for $33.99 a month").tap();
    await expect(screen.getByText("Waiting for approval")).toBeVisible();
    await screen.getByRole("button", "Done").tap();
    await expect(screen.getByTestId("plan-notice")).toBeVisible();
  });
});
