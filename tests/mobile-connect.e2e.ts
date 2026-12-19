import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiBaseUrl, apiUrl } from "./support/flows/api";

test.describe("link mobile from settings", () => {
  test("shows the QR inline, regenerates it, and the landing page hands the code to the app", async ({
    account,
    app,
    request,
    screen,
  }) => {
    await app.open("/settings/mobile");

    // The page shows the QR inline as soon as it opens; no modal, no extra click.
    await expect(screen.getByTestId("connect-phone-qr")).toBeVisible();
    await expect(screen.getByTestId("connect-phone-modal")).toHaveCount(0);
    await expect(screen.getByTestId("connect-phone-countdown")).toContainText(
      "Expires in",
    );

    await screen.getByTestId("connect-phone-refresh").tap();
    await expect(screen.getByTestId("connect-phone-countdown")).toContainText(
      "Expires in",
    );

    // Mint a code like the QR does and open the page it points at.
    const created = await request.post(apiUrl("/api/v1/mobile-auth/qr"), {
      headers: account.headers,
    });
    expect(created.status).toBe(200);
    const { code } = await created.json<{ code: string; expires_in: number }>();
    const apiOrigin = apiBaseUrl();
    const query = `code=${encodeURIComponent(code)}&api=${encodeURIComponent(apiOrigin)}`;
    await app.open(`/connect-phone?${query}`);

    const openApp = screen.getByTestId("connect-phone-open-app");
    await expect(openApp).toBeVisible();
    await expect(openApp).toHaveAttribute(
      "href",
      `gaiamobile://auth/qr?${query}`,
    );
    await expect(
      screen.getByTestId("connect-phone-install-steps"),
    ).toBeVisible();
  });

  test("lists a linked phone and unlinks it, revoking its token", async ({
    account,
    app,
    request,
    screen,
  }) => {
    // Mint a code and claim it the way the app does, linking a phone to this account.
    const created = await request.post(apiUrl("/api/v1/mobile-auth/qr"), {
      headers: account.headers,
    });
    const { code } = await created.json<{ code: string }>();
    const claimed = await request.post(apiUrl("/api/v1/mobile-auth/qr/claim"), {
      json: {
        code,
        device_id: "e2e-phone",
        device_name: "E2E iPhone",
        device_model: "iPhone 17",
        platform: "ios",
        os_version: "27.2",
      },
    });
    expect(claimed.status).toBe(200);
    const { token } = await claimed.json<{ token: string }>();

    const listed = await request.get(apiUrl("/api/v1/mobile-auth/devices"), {
      headers: account.headers,
    });
    const { devices } = await listed.json<{
      devices: { id: string; name: string }[];
    }>();
    const linked = devices.find((device) => device.name === "E2E iPhone");
    expect(linked).toBeTruthy();

    // The phone's device token signs it in before it is unlinked.
    const before = await request.get(apiUrl("/api/v1/user/me"), {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(before.status).toBe(200);

    await app.open("/settings/mobile");
    const row = screen.getByTestId(`unlink-device-${linked?.id}`);
    await expect(row).toBeVisible();
    await expect(screen.getByText("E2E iPhone")).toBeVisible();
    await row.tap();
    await expect(screen.getByTestId("confirm-unlink-device")).toBeVisible();
    await screen.getByTestId("confirm-unlink-device").tap();

    await expect(screen.getByTestId(`unlink-device-${linked?.id}`)).toHaveCount(
      0,
    );

    // Its token is revoked: the phone is signed out on the next request.
    const after = await request.get(apiUrl("/api/v1/user/me"), {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(after.status).toBe(401);
  });
});
