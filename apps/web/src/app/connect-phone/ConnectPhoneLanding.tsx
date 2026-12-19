"use client";

import { QrCodeIcon, SmartPhone01Icon } from "@icons";
import { useEffect, useMemo, useRef } from "react";

interface ConnectPhoneLandingProps {
  code: string | null;
  apiOrigin: string;
  installUrl: string | null;
}

/**
 * The page a scanned QR opens. It hands the one-time code to the Gaia app via
 * `gaiamobile://auth/qr`, with a big manual button and install steps as the
 * fallback when the app is not installed or the automatic open is blocked.
 */
export function ConnectPhoneLanding({
  code,
  apiOrigin,
  installUrl,
}: ConnectPhoneLandingProps) {
  const deepLink = useMemo(
    () =>
      code
        ? `gaiamobile://auth/qr?code=${encodeURIComponent(code)}&api=${encodeURIComponent(apiOrigin)}`
        : null,
    [apiOrigin, code],
  );
  const attemptedRef = useRef(false);

  useEffect(() => {
    if (!deepLink || attemptedRef.current) return;
    attemptedRef.current = true;
    if (!/iPhone|iPad|iPod/i.test(navigator.userAgent)) return;
    const timer = window.setTimeout(() => {
      window.location.href = deepLink;
    }, 450);
    return () => window.clearTimeout(timer);
  }, [deepLink]);

  return (
    <main
      data-testid="connect-phone-landing"
      className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#05070d] p-5 text-zinc-100"
    >
      <div
        aria-hidden
        className="pointer-events-none absolute -top-40 left-1/2 size-[560px] -translate-x-1/2 rounded-full bg-[radial-gradient(circle,rgba(0,187,255,0.22),transparent_65%)]"
      />
      <div
        aria-hidden
        className="pointer-events-none absolute -bottom-48 right-[-120px] size-[480px] rounded-full bg-[radial-gradient(circle,rgba(94,96,255,0.16),transparent_65%)]"
      />

      <div className="relative w-full max-w-md rounded-3xl border border-white/10 bg-white/[0.04] p-7 shadow-2xl backdrop-blur-xl">
        <div className="mb-6 flex items-center gap-3">
          <span className="flex size-11 items-center justify-center rounded-2xl bg-[#00bbff]/15 text-[#3cc8ff]">
            <QrCodeIcon width={22} height={22} />
          </span>
          <div>
            <p className="text-xs font-semibold tracking-wide text-zinc-400">
              GAIA
            </p>
            <h1 className="text-xl font-semibold text-white">
              Open Gaia on your phone
            </h1>
          </div>
        </div>

        {deepLink ? (
          <>
            <p className="text-sm leading-6 text-zinc-300">
              Tap the button below to finish signing in. Gaia opens with a
              one-time code and takes you straight to your chats.
            </p>

            <a
              href={deepLink}
              data-testid="connect-phone-open-app"
              className="mt-6 flex w-full items-center justify-center gap-2 rounded-2xl bg-[#00bbff] px-5 py-4 text-base font-semibold text-black transition hover:bg-[#33c9ff] active:scale-[0.99]"
            >
              <SmartPhone01Icon width={19} height={19} />
              Open in Gaia
            </a>

            <p className="mt-3 text-center text-xs leading-5 text-zinc-500">
              If iOS asks “Open in Gaia?”, tap Open. The code is single-use and
              expires in two minutes; scan a fresh QR in chat if it has expired.
            </p>
          </>
        ) : (
          <div data-testid="connect-phone-no-code">
            <p className="text-sm leading-6 text-zinc-300">
              This link has no sign-in code. Open the Gaia chat on the web, tap{" "}
              <span className="font-semibold text-white">Connect phone</span>,
              and scan the fresh QR code with your iPhone Camera.
            </p>
            <a
              href="/c"
              className="mt-6 flex w-full items-center justify-center rounded-2xl bg-white/10 px-5 py-3.5 text-sm font-semibold text-white transition hover:bg-white/15"
            >
              Back to Gaia chat
            </a>
          </div>
        )}

        <div
          data-testid="connect-phone-install-steps"
          className="mt-7 rounded-2xl border border-white/10 bg-black/25 p-4"
        >
          <p className="text-sm font-semibold text-white">
            Don&apos;t have the app yet?
          </p>
          <ol className="mt-2 list-decimal space-y-1.5 pl-4 text-xs leading-5 text-zinc-400">
            <li>
              {installUrl ? (
                <>
                  Install Gaia on your iPhone from{" "}
                  <a
                    href={installUrl}
                    className="font-semibold text-[#3cc8ff] underline underline-offset-2"
                  >
                    the install link
                  </a>
                  .
                </>
              ) : (
                <>
                  Install Gaia on your iPhone from the build link or your Mac.
                </>
              )}
            </li>
            <li>Come back to this page and tap “Open in Gaia”.</li>
            <li>
              If the code has expired, scan a fresh QR from the Connect phone
              dialog in chat.
            </li>
          </ol>
        </div>
      </div>
    </main>
  );
}
