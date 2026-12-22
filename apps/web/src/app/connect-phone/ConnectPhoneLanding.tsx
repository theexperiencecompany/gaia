"use client";

import { Link } from "@heroui/react";
import Image from "next/image";
import { useEffect, useMemo, useRef } from "react";
import { buttonVariants } from "@/components/shared/buttonVariants";

interface ConnectPhoneLandingProps {
  code: string | null;
  apiOrigin: string;
  installUrl: string | null;
}

const AUTO_OPEN_DELAY_MS = 450;

/**
 * The page a QR opens in the phone's Camera. It hands the single-use code to the
 * app, with a button for when the automatic open is blocked or the app is missing.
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
    }, AUTO_OPEN_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [deepLink]);

  const buttonClass = buttonVariants({
    variant: "primary",
    size: "lg",
    fullWidth: true,
    // Link sets its own text colour, which would win over the button's.
    className: "text-accent-foreground",
  });

  return (
    <main
      data-testid="connect-phone-landing"
      className="flex min-h-dvh flex-col items-center justify-between bg-primary-bg px-6 pb-10 pt-24 text-center text-white"
    >
      <div className="flex flex-1 flex-col items-center justify-center gap-2">
        <Image
          src="/images/logos/logo.webp"
          alt="GAIA"
          width={72}
          height={72}
          className="mb-4 object-contain"
        />
        <h1 className="text-2xl font-semibold">
          {deepLink ? "Finish signing in" : "This link has no code"}
        </h1>
        <p className="max-w-xs text-pretty text-zinc-400">
          {deepLink
            ? "Open GAIA to sign in on this phone."
            : "On your computer, open Settings, then Link mobile, and scan the code there."}
        </p>
      </div>

      {deepLink ? (
        <div className="flex w-full max-w-sm flex-col items-center gap-4">
          <Link
            href={deepLink}
            data-testid="connect-phone-open-app"
            className={buttonClass}
          >
            Open GAIA
          </Link>
          <p
            data-testid="connect-phone-install-steps"
            className="text-pretty text-sm text-zinc-500"
          >
            {installUrl ? (
              <>
                Don&apos;t have the app?{" "}
                <Link href={installUrl} className="text-sm">
                  Download it
                </Link>
                , then come back here.
              </>
            ) : (
              "You need the GAIA app on this phone first."
            )}
          </p>
        </div>
      ) : (
        <p data-testid="connect-phone-no-code" className="sr-only">
          No sign-in code in this link.
        </p>
      )}
    </main>
  );
}
