"use client";

import { Alert01Icon, Cancel01Icon } from "@icons";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";

const PING_URL = `${process.env.NEXT_PUBLIC_API_BASE_URL}ping`;
const STATUS_URL = "https://status.heygaia.io";
const POLL_INTERVAL = 60_000;

export default function StatusBanner() {
  const [isDown, setIsDown] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const isSelfHost = useDeployment().kind === "selfhost";

  const checkStatus = useCallback(async () => {
    try {
      // A status probe, not an API call: in production it targets the public
      // ping endpoint directly, so it stays off the app's API client.
      const res = await fetch(PING_URL, { cache: "no-store" });
      if (res.ok) {
        setIsDown(false);
      } else {
        setIsDown(true);
        setDismissed(false);
      }
    } catch {
      setIsDown(true);
      setDismissed(false);
    }
  }, []);

  useEffect(() => {
    checkStatus();
    intervalRef.current = setInterval(checkStatus, POLL_INTERVAL);
    return () => {
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [checkStatus]);

  if (!isDown || dismissed) return null;

  return (
    <div className="flex w-full items-center justify-between gap-3 bg-warning-soft px-4 py-2 text-sm text-warning">
      <div className="flex items-center gap-2">
        <Alert01Icon className="size-4 shrink-0" />
        <span>
          {isSelfHost ? (
            "Can't reach your GAIA API. Check that the backend is running."
          ) : (
            <>
              We&apos;re experiencing some issues. Some features may be
              unavailable.{" "}
              <Link
                href={STATUS_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2 hover:text-warning"
              >
                Learn more
              </Link>
            </>
          )}
        </span>
      </div>
      <GaiaButton
        isIconOnly
        size="sm"
        variant="ghost"
        aria-label="Dismiss status banner"
        onPress={() => setDismissed(true)}
      >
        <Cancel01Icon className="size-4" />
      </GaiaButton>
    </div>
  );
}
