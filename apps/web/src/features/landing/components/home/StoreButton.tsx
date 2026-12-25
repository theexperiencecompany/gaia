"use client";

import { Tooltip } from "@heroui/react";
import dynamic from "next/dynamic";
import type { ReactNode } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import { buttonVariants } from "@/components/shared/buttonVariants";
import { appConfig } from "@/config/appConfig";

// Only a pointer over a button needs the code that draws them.
const GaiaQr = dynamic(
  () => import("@/components/shared/GaiaQr").then((m) => m.GaiaQr),
  { ssr: false },
);

const QR_SIZE = 176;

interface StoreButtonProps {
  store: string;
  /** The app's page in the store; null until it is out. */
  href: string | null;
  /** What the code is scanned with. */
  device: string;
  /** The store's logo. */
  children: ReactNode;
}

/** A store's button, or the waitlist until the app is out: a tap opens it, and a pointer gets a code to scan with the phone it is for. */
export function StoreButton({
  store,
  href,
  device,
  children,
}: Readonly<StoreButtonProps>) {
  const target = href ?? appConfig.site.mobileWaitlist;
  return (
    <Tooltip delay={120} closeDelay={80}>
      <Tooltip.Trigger>
        <SiteLink
          href={target}
          target="_blank"
          rel="noopener noreferrer"
          className={buttonVariants({ variant: "default-soft", size: "lg" })}
        >
          {children}
          {store}
          {!href && <span className="text-ink-muted">Coming soon</span>}
        </SiteLink>
      </Tooltip.Trigger>
      <Tooltip.Content
        placement="bottom"
        offset={12}
        className="scheme-light max-w-none rounded-3xl bg-sheet p-5 text-center"
      >
        <div className="mx-auto" style={{ width: QR_SIZE, height: QR_SIZE }}>
          <GaiaQr
            value={target}
            size={QR_SIZE}
            logo="/images/landing/gaia-qr.webp"
            logoSize={46}
          />
        </div>
        <p className="mt-3 text-sm text-ink">
          {href
            ? `Scan with your ${device}`
            : `Scan with your ${device} to join the waitlist`}
        </p>
      </Tooltip.Content>
    </Tooltip>
  );
}
