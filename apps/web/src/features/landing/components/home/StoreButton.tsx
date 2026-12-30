"use client";

import { Tooltip } from "@heroui/react";
import type { ReactNode } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import { buttonVariants } from "@/components/shared/buttonVariants";
import { overlayVariants } from "@/components/shared/controlVariants";
import { appConfig } from "@/config/appConfig";
import { clientLazy } from "@/lib/clientLazy";

// Only a pointer over a button needs the code that draws them.
const GaiaQr = clientLazy(() =>
  import("@/components/shared/GaiaQr").then((m) => ({ default: m.GaiaQr })),
);

const QR_SIZE = 164;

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
        placement="right top"
        offset={28}
        containerPadding={16}
        className={overlayVariants({
          surface: "bare",
          className: "max-w-none",
        })}
      >
        <div className="rounded-3xl bg-control p-2.5 text-center outline-3 outline-gap">
          {/* A code needs white around it, four of its dots wide, or cameras miss its corners. */}
          <div className="flex justify-center rounded-2xl bg-sheet p-5">
            <GaiaQr
              value={target}
              size={QR_SIZE}
              logo="/images/landing/gaia-qr.webp"
              logoSize={42}
            />
          </div>
          <div className="px-3 pt-3 pb-2 copy-note leading-snug">
            <p className="font-medium text-ink-strong">
              Scan with your {device}
            </p>
            <p className="text-ink-body">
              {href ? `to open ${store}` : "to join the waitlist"}
            </p>
          </div>
        </div>
      </Tooltip.Content>
    </Tooltip>
  );
}
