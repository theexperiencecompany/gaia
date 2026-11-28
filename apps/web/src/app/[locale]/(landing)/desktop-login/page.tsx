import {
  DESKTOP_SERVER_FORM_PARAM,
  type DesktopServerFormReason,
} from "@shared/desktop-tools";

import { EffectAuthDesktopLoginBranch } from "@/components/effect/EffectAuthBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { resolveInstanceAuthMode } from "@/features/auth/api/serverSetupStatusApi";

import { DesktopLoginClient } from "./desktop-login-client";

function isServerFormReason(value: unknown): value is DesktopServerFormReason {
  return value === "choose" || value === "unreachable";
}

/** The `?effect=1` preview's API origin, the same base the other ports use. */
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/**
 * Desktop login: resolves the instance auth mode on the server (a self-hosted
 * server signs in at its own /login), and whether the desktop app opened this
 * page for its server form; the interactive Electron flow lives in
 * ./desktop-login-client.
 */
export default async function DesktopLoginPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { [DESKTOP_SERVER_FORM_PARAM]: reason, effect } = await searchParams;
  const isSelfHosted = (await resolveInstanceAuthMode()) === "local";
  const serverFormReason = isServerFormReason(reason) ? reason : null;
  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectAuthDesktopLoginBranch
        apiBaseUrl={API_BASE_URL}
        isSelfHosted={isSelfHosted}
        serverFormReason={serverFormReason}
      />
    );
  }
  return (
    <DesktopLoginClient
      isSelfHosted={isSelfHosted}
      serverFormReason={serverFormReason}
    />
  );
}
