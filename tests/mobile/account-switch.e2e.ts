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
} from "./support/fixtures";

const FIRST_PERSONS_CHAT = "Sample conversation 1";

test.beforeEach(async ({ app, device, screen }) => {
  await device.setAppearance("dark");
  await device.clearKeychain();
  await app.clearState();
  await app.open();
  await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
});

describe("a second person signing in on the phone", () => {
  // Seen on master: an answer still on its way for the first person was saved into the second's list.
  test("they never see the first person's chats, now or after a restart", async ({
    account,
    app,
    device,
    request,
    screen,
  }) => {
    const second = await createAccount(request, { conversations: 0 });
    const door = new Door();
    await door.unlock();
    try {
      await signIn(
        device,
        screen,
        await createQrCode(request, account),
        door.origin,
      );
      await expect(screen.getByTestId("new-chat-hero")).toBeVisible();
      await screen.getByTestId("chat-menu-button").tap();
      const firstChat = screen.getByText(FIRST_PERSONS_CHAT, { exact: false });
      await expect(firstChat).toBeVisible();

      door.hold((path) => path.includes("/conversations/batch-sync"));
      await firstChat.tap();
      await expect.poll(() => door.held).toBeGreaterThan(0);

      await signIn(
        device,
        screen,
        await createQrCode(request, second),
        door.origin,
      );
      await expect(screen.getByTestId("new-chat-hero")).toBeVisible();
      door.release();

      await screen.getByTestId("chat-menu-button").tap();
      await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
      await expect(firstChat).toHaveCount(0);
      // The phone gave up the first person's sign-in, so the server ends it too.
      await expect
        .poll(async () => (await linkedPhones(request, account)).length)
        .toBe(0);

      await device.closeApp();
      await app.open();
      await expect(screen.getByTestId("chat-screen")).toBeVisible();
      await screen.getByTestId("chat-menu-button").tap();
      await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
      await expect(firstChat).toHaveCount(0);
    } finally {
      await door.shut();
      await removeAccount(request, second);
    }
  });
});
