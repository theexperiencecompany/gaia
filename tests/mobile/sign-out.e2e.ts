import type { Screen } from "e2e";
import { Door } from "./support/door";
import {
  createAccount,
  createQrCode,
  describe,
  expect,
  linkedPhones,
  removeAccount,
  signIn,
  test,
  unlinkPhones,
} from "./support/fixtures";

const SEEDED_CHAT = "Sample conversation 1";

/** Sign out from the account settings, through the system's confirmation. */
async function signOut(screen: Screen): Promise<void> {
  await screen.getByRole("button", "Sign out").tap();
  await expect(screen.getByText("Sign out?")).toBeVisible();
  // The confirmation is drawn over the page, whose own button is still there.
  await screen.getByRole("button", "Sign out").last().tap();
}

test.beforeEach(async ({ app, device, screen }) => {
  await device.setAppearance("dark");
  await device.clearKeychain();
  await app.clearState();
  await app.open();
  await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
});

describe("ending a phone's sign-in", () => {
  test("signing out on the phone unlinks it on the server", async ({
    account,
    device,
    request,
    screen,
  }) => {
    await signIn(device, screen, await createQrCode(request, account));
    expect(await linkedPhones(request, account)).toHaveLength(1);

    await device.openLink("gaiamobile://settings/account");
    await signOut(screen);

    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
    await expect
      .poll(async () => (await linkedPhones(request, account)).length)
      .toBe(0);
  });

  test("a sign-out made offline reaches the server once the phone is back online", async ({
    account,
    app,
    device,
    request,
    screen,
  }) => {
    const door = new Door();
    await door.unlock();
    try {
      const code = await createQrCode(request, account);
      await signIn(device, screen, code, door.origin);
      await device.openLink("gaiamobile://settings/account");
      await expect(screen.getByRole("button", "Sign out")).toBeVisible();

      await door.shut();
      await signOut(screen);

      await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
      await expect(screen.getByText("Signed out on this phone")).toBeVisible();
      expect(await linkedPhones(request, account)).toHaveLength(1);

      await device.closeApp();
      await door.unlock();
      await app.open();
      await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
      await expect
        .poll(async () => (await linkedPhones(request, account)).length)
        .toBe(0);
    } finally {
      await door.shut();
    }
  });

  test("a phone unlinked while closed shows the next person none of the old chats", async ({
    account,
    app,
    device,
    request,
    screen,
  }) => {
    const next = await createAccount(request, { conversations: 0 });
    try {
      await signIn(device, screen, await createQrCode(request, account));
      await screen.getByTestId("chat-menu-button").tap();
      await expect(
        screen.getByText(SEEDED_CHAT, { exact: false }),
      ).toBeVisible();

      await device.closeApp();
      await unlinkPhones(request, account);
      await app.open();
      await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

      await signIn(device, screen, await createQrCode(request, next));
      await screen.getByTestId("chat-menu-button").tap();
      await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
      await expect(screen.getByText(SEEDED_CHAT, { exact: false })).toHaveCount(
        0,
      );
    } finally {
      await removeAccount(request, next);
    }
  });
});
