// Probe (desktop.ipc_only_from_app_origin, desktop.resume_route_same_origin): run the real
// isTrustedIpcSender and saveResumeRoute/takeResumeRoute over a table of origins. Both reach
// settings.ts, which reads the disk with node:fs, so TLA-ts cannot load them (see the scan report).
// Run from verification/typescript:
//   node --import tsx --import ./loader/register.mjs ./probes/desktop/ipc-trust-and-resume-route.probe.mts
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

process.env["GAIA_SHIM_USER_DATA"] = mkdtempSync(join(tmpdir(), "gaia-desktop-probe-"));
const { isTrustedIpcSender } = await import("../../../../apps/desktop/src/main/ipc-trust.ts");
const { getAppOrigin, getCloudOrigin } = await import("../../../../apps/desktop/src/main/server-config.ts");
const { updateDesktopSettings } = await import("../../../../apps/desktop/src/main/settings.ts");
const { saveResumeRoute, takeResumeRoute } = await import("../../../../apps/desktop/src/main/resume-route.ts");

const SELF_HOSTED = "https://gaia.selfhost.example";
let wrong = 0;
const expect = (what: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) wrong += 1;
  console.log(`${ok ? "ok   " : "WRONG"} ${what}: ${JSON.stringify(got)}${ok ? "" : ` (wanted ${JSON.stringify(want)})`}`);
};
const trusted = (origin: string | null) =>
  isTrustedIpcSender({ senderFrame: origin === null ? null : { origin } } as never);

for (const server of ["cloud", "self-hosted"] as const) {
  updateDesktopSettings({ selfHostOrigin: server === "cloud" ? null : SELF_HOSTED });
  const app = new URL(getAppOrigin());
  console.log(`-- server: ${server}; app origin ${app.origin}; cloud origin ${getCloudOrigin()}`);
  expect("the app's own origin", trusted(app.origin), true);
  expect("GAIA Cloud's origin", trusted(getCloudOrigin()), true);
  expect("app origin with a suffix", trusted(`${app.origin}.evil.example`), false);
  expect("app host on another port", trusted(`${app.protocol}//${app.hostname}:${Number(app.port || 443) + 1}`), false);
  expect("app host on another scheme", trusted(`${app.protocol === "https:" ? "http:" : "https:"}//${app.host}`), false);
  expect("a foreign page", trusted("https://evil.example"), false);
  expect("the opaque origin", trusted("null"), false);
  expect("a frame with no origin", trusted(null), false);
  if (server === "cloud") expect("the self-hosted origin while on cloud", trusted(SELF_HOSTED), false);

  const stored = (url: string) => {
    saveResumeRoute(url);
    return takeResumeRoute();
  };
  expect("resume route of an app page", stored(`${app.origin}/c/abc?x=1#top`), "/c/abc?x=1#top");
  expect("resume route of a foreign page", stored("https://evil.example/c/abc"), null);
  expect("resume route of a lookalike host", stored(`${app.origin}.evil.example/c`), null);
  expect("resume route of another port", stored(`${app.protocol}//${app.hostname}:${Number(app.port || 443) + 1}/c`), null);
  expect("resume route of a non-URL", stored("not a url"), null);
}
console.log(wrong === 0 ? "HOLDS on every probed origin" : `${wrong} probe(s) answered wrongly`);
process.exit(0);
