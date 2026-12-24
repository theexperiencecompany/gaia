import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { test as base, type MobileFixtures } from "@e2e-dev/mobile";
import { type APIRequest, expect, type Screen } from "e2e";

/** Origin of the local GAIA sim stack the suite runs against (ports from .env.worktree). */
export const API_ORIGIN = (
  process.env.GAIA_API_ORIGIN ??
  `http://localhost:${process.env.API_PORT ?? "8120"}`
).replace(/\/+$/, "");

const API = `${API_ORIGIN}/api/v1`;

export interface MobileAccount {
  email: string;
  userId: string;
  /** Sign API calls in as this dev-bypass user (local stack only). */
  headers: Record<string, string>;
}

interface AccountOptions {
  conversations?: number;
  /** Has not finished onboarding. */
  isNew?: boolean;
  name?: string;
}

/** Mint a fresh dev user with onboarding complete and (by default) one seeded conversation. */
export async function createAccount(
  request: APIRequest,
  {
    conversations = 1,
    isNew = false,
    name = "Mobile E2E",
  }: AccountOptions = {},
): Promise<MobileAccount> {
  const email = `mobile-e2e-${randomUUID()}@example.test`;
  const created = await request.post(`${API}/dev/users`, {
    json: { email, name },
  });
  if (created.status !== 200) {
    throw new Error(`mint dev user: ${created.status} ${await created.text()}`);
  }
  const { id } = await created.json<{ id: string }>();
  const seeded = await request.post(`${API}/dev/seed`, {
    json: {
      email,
      conversations,
      todos: 0,
      pro: true,
    },
  });
  if (seeded.status !== 200) {
    throw new Error(`seed dev user: ${seeded.status} ${await seeded.text()}`);
  }
  const headers = { "X-Dev-User": email };
  if (isNew) {
    // Seeding finishes onboarding; the product's own restart opens it again.
    const reset = await request.post(`${API}/onboarding/reset`, { headers });
    if (reset.status !== 200)
      throw new Error(
        `reset onboarding: ${reset.status} ${await reset.text()}`,
      );
  }
  return { email, userId: id, headers };
}

interface AccountOnboarding {
  completed: boolean;
  preferences: Record<string, unknown>;
}

/** What the server holds of the account's onboarding. */
export async function onboardingOf(
  request: APIRequest,
  account: MobileAccount,
): Promise<AccountOnboarding> {
  const response = await request.get(`${API}/user/me`, {
    headers: account.headers,
  });
  if (response.status !== 200)
    throw new Error(
      `read account: ${response.status} ${await response.text()}`,
    );
  return (await response.json<{ onboarding: AccountOnboarding }>()).onboarding;
}

export async function removeAccount(
  request: APIRequest,
  account: MobileAccount,
): Promise<void> {
  await request.delete(`${API}/dev/users/${encodeURIComponent(account.email)}`);
}

/** Mint a one-time QR login code for the account, exactly as web chat does. */
export async function createQrCode(
  request: APIRequest,
  account: MobileAccount,
): Promise<string> {
  const response = await request.post(`${API}/mobile-auth/qr`, {
    headers: account.headers,
  });
  if (response.status !== 200) {
    throw new Error(
      `create QR code: ${response.status} ${await response.text()}`,
    );
  }
  const { code } = await response.json<{ code: string; expires_in: number }>();
  return code;
}

/** The deep link the connect-phone landing page opens for a scanned code. */
export function qrDeepLink(code: string, origin: string = API_ORIGIN): string {
  return `gaiamobile://auth/qr?code=${encodeURIComponent(code)}&api=${encodeURIComponent(origin)}`;
}

/** Scan the code the web shows, through origin when the test stands between phone and API. */
export async function scanCode(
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
}

/** Sign in someone who goes straight to their chat. */
export async function signIn(
  device: MobileFixtures["device"],
  screen: Screen,
  code: string,
  origin?: string,
): Promise<void> {
  await scanCode(device, screen, code, origin);
  await expect(screen.getByTestId("chat-screen")).toBeVisible();
}

/** The titles of the account's chats the server holds as unread. */
export async function unreadChats(
  request: APIRequest,
  account: MobileAccount,
): Promise<string[]> {
  const response = await request.get(`${API}/conversations`, {
    headers: account.headers,
  });
  if (response.status !== 200)
    throw new Error(`list chats: ${response.status} ${await response.text()}`);
  const { conversations } = await response.json<{
    conversations: { description: string; is_unread: boolean }[];
  }>();
  return conversations
    .filter(({ is_unread }) => is_unread)
    .map(({ description }) => description);
}

interface LinkedPhone {
  id: string;
}

/** The phones the web's settings list as signed in to the account. */
export async function linkedPhones(
  request: APIRequest,
  account: MobileAccount,
): Promise<LinkedPhone[]> {
  const response = await request.get(`${API}/mobile-auth/devices`, {
    headers: account.headers,
  });
  if (response.status !== 200)
    throw new Error(`list phones: ${response.status} ${await response.text()}`);
  return (await response.json<{ devices: LinkedPhone[] }>()).devices;
}

/** Unlink every phone of the account, as its owner does on the web. */
export async function unlinkPhones(
  request: APIRequest,
  account: MobileAccount,
): Promise<void> {
  for (const { id } of await linkedPhones(request, account)) {
    const response = await request.delete(`${API}/mobile-auth/devices/${id}`, {
      headers: account.headers,
    });
    if (response.status !== 200)
      throw new Error(
        `unlink phone: ${response.status} ${await response.text()}`,
      );
  }
}

interface WorkerFixtures {
  /** Install the built simulator app once per worker. */
  // biome-ignore lint/suspicious/noConfusingVoidType: value-less worker fixture
  appInstalled: void;
}

interface TestFixtures {
  account: MobileAccount;
}

/** Pre-grant camera so the scanner's automatic request resolves without the iOS system alert. */
function grantCamera(): void {
  const device = process.env.MOBILE_SIM_DEVICE ?? "";
  const target = /^[0-9a-f-]{36}$/i.test(device) ? device : "booted";
  try {
    execFileSync(
      "xcrun",
      ["simctl", "privacy", target, "grant", "camera", "io.heygaia.gaiamobile"],
      { stdio: "ignore" },
    );
  } catch {
    // Without a simulator to grant on, the scanner's in-app permission state still works.
  }
}

export const test = base.extend<TestFixtures, WorkerFixtures>({
  appInstalled: [
    async ({ device }, use) => {
      grantCamera();
      await device.installApp();
      await use();
    },
    { scope: "worker", auto: true },
  ],
  account: async ({ request }, use) => {
    const account = await createAccount(request);
    try {
      await use(account);
    } finally {
      await removeAccount(request, account);
    }
  },
});

export { describe } from "@e2e-dev/mobile";
export { expect };
