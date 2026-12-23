import {
  createServer,
  connect as dial,
  type Server,
  type Socket,
} from "node:net";
import type { MobileFixtures } from "@e2e-dev/mobile";
import type { Screen } from "e2e";
import {
  API_ORIGIN,
  createAccount,
  createQrCode,
  describe,
  expect,
  linkedPhones,
  qrDeepLink,
  removeAccount,
  test,
  unlinkPhones,
} from "./support/fixtures";

const SEEDED_CHAT = "Sample conversation 1";

/** The API behind a door the test can shut: what a phone sees when it loses its connection. */
class Door {
  private readonly sockets = new Set<Socket>();
  private server: Server | null = null;
  private port = 0;

  get origin(): string {
    return `http://localhost:${this.port}`;
  }

  async unlock(): Promise<void> {
    const api = new URL(API_ORIGIN);
    const server = createServer((phone) => {
      const upstream = dial(Number(api.port), api.hostname);
      for (const socket of [phone, upstream]) {
        this.sockets.add(socket);
        socket.on("error", () => socket.destroy());
        socket.on("close", () => this.sockets.delete(socket));
      }
      phone.pipe(upstream).pipe(phone);
    });
    await new Promise<void>((resolve) => server.listen(this.port, resolve));
    const address = server.address();
    if (address === null || typeof address === "string")
      throw new Error("the door listens on no port");
    this.port = address.port;
    this.server = server;
  }

  async shut(): Promise<void> {
    const { server } = this;
    if (!server) return;
    this.server = null;
    const closed = new Promise((resolve) => server.close(resolve));
    for (const socket of this.sockets) socket.destroy();
    await closed;
  }
}

/** Scan the code the web shows, through origin when the test stands between phone and API. */
async function signIn(
  device: MobileFixtures["device"],
  screen: Screen,
  code: string,
  origin?: string,
): Promise<void> {
  await device.openLink(qrDeepLink(code, origin));
  // iOS may ask "Open in “Gaia”?" when a custom scheme opens from outside the app.
  await screen
    .getByRole("button", "Open")
    .tap({ timeout: 10_000 })
    .catch(() => undefined);
  await screen.getByTestId("qr-login-screen-confirm").tap();
  await expect(screen.getByTestId("chat-screen")).toBeVisible();
}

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
  await expect(screen.getByTestId("login-wordmark")).toBeVisible();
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

    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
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

      await expect(screen.getByTestId("login-wordmark")).toBeVisible();
      await expect(screen.getByText("Signed out on this phone")).toBeVisible();
      expect(await linkedPhones(request, account)).toHaveLength(1);

      await device.closeApp();
      await door.unlock();
      await app.open();
      await expect(screen.getByTestId("login-wordmark")).toBeVisible();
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
      await expect(screen.getByTestId("login-wordmark")).toBeVisible();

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
