import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { parseEnv } from "node:util";
import type { Browser, WebApp } from "@e2e-dev/web";
import { test } from "@e2e-dev/web";
import type {
  FileData,
  InviteCreatedResponse,
  ReadinessResponse,
  TodoListResponse,
} from "@gaia/shared/api/generated";
import { SETUP_TOKEN_PARAM } from "@gaia/shared/constants/setupLink";
import type { Screen } from "e2e";
import { expect } from "e2e";

/**
 * The self-host journey on a stack `gaia up --code-sandbox` booted from this
 * checkout, with the scripted LLM stub (tools/llm-stub) as the `custom`
 * provider. Serial: each step builds on the instance state the last one left.
 */

const REPO_ROOT = process.env.GAIA_REPO_ROOT;
const STUB_BASE_URL = process.env.LLM_STUB_BASE_URL;
const STUB_MODEL = "gaia-e2e-stub";
const COMPOSER_PLACEHOLDER = "What can I do for you today?";
const SEND_PATH = /\/conversations\/[^/]+\/messages$/;
const HTTP_ACCEPTED = 202;

const ADMIN = {
  email: "admin@selfhost.example",
  password: "admin-e2e-password",
};
const MEMBER = {
  email: "member@selfhost.example",
  password: "member-e2e-password",
};

// 1x1 transparent PNG.
const PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

function requireEnv(name: string, value: string | undefined): string {
  if (!value) throw new Error(`${name} must be set by the selfhost-e2e lane`);
  return value;
}

/** Freeze or thaw the stack's PostgreSQL through the lane's concept script. */
function postgres(action: "pause" | "unpause"): void {
  const root = requireEnv("GAIA_REPO_ROOT", REPO_ROOT);
  execFileSync(
    "bash",
    [path.join(root, "scripts/ci/selfhost.sh"), "postgres", action],
    { stdio: "inherit" },
  );
}

/** The fragment of the setup link `gaia up` printed, from the .env it wrote. */
function setupLinkFragment(): string {
  const root = requireEnv("GAIA_REPO_ROOT", REPO_ROOT);
  const env = parseEnv(readFileSync(path.join(root, "apps/api/.env"), "utf-8"));
  return `#${SETUP_TOKEN_PARAM}=${requireEnv("SETUP_TOKEN", env.SETUP_TOKEN)}`;
}

/** The cookies the browser would send to the app, as one request header. */
async function cookieHeader(
  browser: Browser,
  app: WebApp,
): Promise<Record<string, string>> {
  const cookies = await browser.cookies(app.baseUrl);
  return {
    cookie: cookies
      .map((cookie) => `${cookie.name}=${cookie.value}`)
      .join("; "),
  };
}

async function signUp(screen: Screen, email: string, password: string) {
  await screen.getByLabel("Email").fill(email);
  await screen.getByLabel("Password", { exact: true }).fill(password);
  await screen.getByRole("button", "Create account").tap();
}

/** Send one chat message and wait for the server to accept it; the reply arrives on the events stream. */
async function sendChat(
  app: WebApp,
  browser: Browser,
  screen: Screen,
  message: string,
): Promise<void> {
  await app.open("/c");
  const composer = screen.getByPlaceholder(COMPOSER_PLACEHOLDER, {
    exact: false,
    visible: true,
  });
  await expect(composer).toBeVisible();
  const accepted = browser.waitForResponse(
    (response) =>
      SEND_PATH.test(new URL(response.url).pathname) &&
      response.request.method === "POST",
    { timeout: 120_000 },
  );
  await composer.fill(message);
  await composer.press("Enter");
  expect((await accepted).status).toBe(HTTP_ACCEPTED);
}

/**
 * Sign in once as the first admin, then every journey test starts from that
 * session. A browser test gets a fresh context, so the page the Playwright
 * version shared across the serial group is replaced by the saved session.
 */
test.setup(
  "the first signup becomes the admin and configures the stub provider",
  { sessions: ["admin"] },
  async ({ app, browser, screen, session }) => {
    await app.open(`/signup${setupLinkFragment()}`);
    await expect(
      screen.getByText(
        "Set up the administrator account for this GAIA instance.",
        { visible: true },
      ),
    ).toBeVisible();
    await signUp(screen, ADMIN.email, ADMIN.password);
    await expect(browser).toHaveURL(/\/setup/);

    // The provider step, through the real wizard.
    await expect(
      screen.getByText("Choose an AI provider", {
        exact: false,
        visible: true,
      }),
    ).toBeVisible();
    await screen.getByRole("button", { name: /Provider$/ }).tap();
    await screen.getByRole("option", { name: /Custom/ }).tap();
    await screen
      .getByLabel("Base URL")
      .fill(requireEnv("LLM_STUB_BASE_URL", STUB_BASE_URL));
    await screen.getByLabel("Model").fill(STUB_MODEL);
    await screen.getByLabel("API key").fill("stub");
    await screen.getByRole("button", { name: /Save/ }).tap();

    // Continue only advances after the save lands and setup status refetches.
    await expect(
      screen.getByRole("button", "Remove", { visible: true }),
    ).toBeVisible();
    await screen.getByRole("button", "Continue").tap();
    await expect(
      screen.getByText("Web search", { exact: false, visible: true }),
    ).toBeVisible();
    await screen.getByRole("button", "Skip for now").tap();
    await expect(
      screen.getByText("Connect your accounts", {
        exact: false,
        visible: true,
      }),
    ).toBeVisible();
    await screen.getByRole("button", "Skip for now").tap();
    await screen.getByRole("link", "Start chatting").tap();
    await expect(browser).toHaveURL(/\/c/);
    await session.save("admin");
  },
);

test.describe("self-host journey", { serial: true, session: "admin" }, () => {
  test("a chat message gets the stub's reply", async ({
    app,
    browser,
    screen,
  }) => {
    const reply = "Hello from the self-host stub.";
    await sendChat(app, browser, screen, `[[say:${reply}]]`);
    await expect(
      screen.getByText(reply, { exact: true, visible: true }).first(),
    ).toBeVisible();
  });

  test("a scripted tool call creates a todo", async ({
    app,
    browser,
    request,
    screen,
  }) => {
    const title = "selfhost-e2e todo";
    await sendChat(
      app,
      browser,
      screen,
      `[[tool:create_todo {"title":"${title}"}]] [[say:Todo added.]]`,
    );
    await expect(
      screen.getByText("Todo added.", { exact: true, visible: true }).first(),
    ).toBeVisible();

    const todos = await request.get("/api/v1/todos", {
      headers: await cookieHeader(browser, app),
    });
    expect(todos.status).toBe(200);
    const body = (await todos.json()) as TodoListResponse;
    expect(body.data.map((todo) => todo.title)).toContain(title);
  });

  test("an uploaded image is served from /api/v1/blobs", async ({
    app,
    browser,
  }) => {
    const headers = await cookieHeader(browser, app);
    // request has no multipart body, so the upload goes through fetch.
    const form = new FormData();
    form.append(
      "file",
      new Blob([new Uint8Array(PIXEL_PNG)], { type: "image/png" }),
      "pixel.png",
    );
    const uploaded = await fetch(new URL("/api/v1/upload", app.baseUrl), {
      method: "POST",
      headers,
      body: form,
    });
    expect(uploaded.status).toBe(201);
    const file = (await uploaded.json()) as FileData;
    const blobUrl = new URL(file.url, app.baseUrl);
    expect(blobUrl.pathname).toMatch(/^\/api\/v1\/blobs\//);

    const served = await fetch(blobUrl, { headers });
    expect(served.status).toBe(200);
    expect(served.headers.get("content-type")).toContain("image/png");
    expect(Buffer.from(await served.arrayBuffer()).equals(PIXEL_PNG)).toBe(
      true,
    );
  });

  test("an invite admits one member and is refused on reuse", async ({
    app,
    browser,
    request,
    screen,
  }) => {
    const created = await request.post("/api/v1/members/invites", {
      headers: await cookieHeader(browser, app),
    });
    expect(created.status).toBe(201);
    const inviteToken = ((await created.json()) as InviteCreatedResponse).token;

    // The member signs up in the same browser, so the admin session steps aside.
    await browser.clearCookies();
    await app.open(`/signup?invite=${encodeURIComponent(inviteToken)}`);
    await expect(
      screen.getByText("Join this GAIA instance.", { visible: true }),
    ).toBeVisible();
    await signUp(screen, MEMBER.email, MEMBER.password);
    await expect(browser).toHaveURL(/\/c/);

    // request keeps no cookies between calls, so an empty one is the stranger.
    const reused = await request.post("/api/v1/auth/signup", {
      json: {
        email: "second@selfhost.example",
        password: "second-e2e-password",
        invite: inviteToken,
      },
    });
    expect(reused.status).toBe(403);

    const member = await cookieHeader(browser, app);
    const members = await request.get("/api/v1/members", { headers: member });
    expect(members.status).toBe(403);
    const providers = await request.put("/api/v1/setup/providers/custom", {
      headers: member,
      json: { model: "hijacked" },
    });
    expect(providers.status).toBe(403);
    await app.open("/settings");
    await app.screenshot("member-settings");
  });

  test("/health/ready reports a paused PostgreSQL and recovers", async ({
    app,
    browser,
    request,
  }) => {
    const headers = await cookieHeader(browser, app);
    const ready = await request.get("/health/ready", { headers });
    expect(ready.status).toBe(200);
    expect(((await ready.json()) as ReadinessResponse).status).toBe("ready");

    postgres("pause");
    try {
      await expect
        .poll(
          async () =>
            (
              await request.get("/health/ready", {
                headers,
                timeout: 60_000,
              })
            ).status,
          { timeout: 60_000 },
        )
        .toBe(503);
      const down = (await (
        await request.get("/health/ready", { headers })
      ).json()) as ReadinessResponse;
      expect(down.status).toBe("not_ready");
      expect(
        down.dependencies.find((dependency) => dependency.name === "postgres")
          ?.ok,
      ).toBe(false);
    } finally {
      postgres("unpause");
    }
    await expect
      .poll(
        async () => (await request.get("/health/ready", { headers })).status,
        { timeout: 120_000 },
      )
      .toBe(200);
  });

  test("code runs in the local sandbox and returns its real output", async ({
    app,
    browser,
    screen,
  }) => {
    // 6*7*1000003 = 42000126: the result appears nowhere in the command text.
    await sendChat(
      app,
      browser,
      screen,
      `[[tool:bash {"command":"echo $((6*7*1000003))"}]] [[say:Code ran.]]`,
    );
    await expect(
      screen.getByText("Code ran.", { exact: true, visible: true }).first(),
    ).toBeVisible();
    // The output is where a user reads it: the reply's tool thread, then the command's row.
    await screen.getByRole("button", { name: /^Used \d+ tools?$/ }).tap();
    const thread = screen.getByRole("group", {
      name: /^Used \d+ tools?$/,
    });
    await thread.getByRole("button", { name: /^Ran echo/ }).tap();
    await expect(
      thread.getByText("stdout: 42000126", {
        exact: true,
        visible: true,
      }),
    ).toBeVisible();
  });
});
