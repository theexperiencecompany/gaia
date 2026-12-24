import type {
  AuthenticatedUserResponse,
  QrCreateResponse,
} from "@gaia/shared/api/generated";

/** A sim stack (scripts/dev/sim-stack.sh up --no-web). Never a real server: this makes accounts. */
const GAIA_API_ORIGIN = process.env.GAIA_API_ORIGIN;
if (
  !GAIA_API_ORIGIN ||
  !/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(GAIA_API_ORIGIN)
)
  throw new Error(
    "Set GAIA_API_ORIGIN to a sim stack on this computer, such as http://localhost:8120",
  );
export const ORIGIN = GAIA_API_ORIGIN;

async function call<T>(
  method: string,
  path: string,
  { as, body }: { as?: string; body?: unknown } = {},
): Promise<T> {
  const response = await fetch(`${ORIGIN}/api/v1${path}`, {
    method,
    headers: {
      ...(as && { "X-Dev-User": as }),
      ...(body !== undefined && { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok)
    throw new Error(
      `${method} ${path}: ${response.status} ${await response.text()}`,
    );
  return response.json();
}

interface AccountOptions {
  chats?: number;
  hasFinished?: boolean;
}

/** A fresh account with Pro, which linking a phone needs, as a server sees it before this phone ever opens. */
export async function createAccount({
  chats = 0,
  hasFinished = false,
}: AccountOptions) {
  const email = `mobile-onboarding-${crypto.randomUUID()}@example.test`;
  await call("POST", "/dev/users", { body: { email, name: "Ada Lovelace" } });
  await call("POST", "/dev/seed", {
    body: { email, pro: true, conversations: chats },
  });
  // Seeding finishes onboarding; the product's own restart opens it again.
  if (!hasFinished) await call("POST", "/onboarding/reset", { as: email });
  return {
    email,
    me: () => call<AuthenticatedUserResponse>("GET", "/user/me", { as: email }),
    conversations: async () =>
      (
        await call<{ conversations: { conversation_id: string }[] }>(
          "GET",
          "/conversations?page=1&limit=10",
          { as: email },
        )
      ).conversations.map(({ conversation_id }) => conversation_id),
    qrCode: async () =>
      (await call<QrCreateResponse>("POST", "/mobile-auth/qr", { as: email }))
        .code,
    remove: () => call("DELETE", `/dev/users/${encodeURIComponent(email)}`),
  };
}

export type Account = Awaited<ReturnType<typeof createAccount>>;
