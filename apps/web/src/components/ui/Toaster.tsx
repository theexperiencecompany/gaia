"use client";

import { type SileoPosition, Toaster as SileoToaster } from "sileo";
import LazyMotionProvider from "@/features/landing/components/LazyMotionProvider";

export interface ToasterProps {
  position?: SileoPosition;
}

/**
 * App-wide Toaster configured with dark theme defaults. Sileo is patched to
 * animate with m.* components, so it needs a LazyMotion ancestor of its own.
 */
export function Toaster({ position = "top-right" }: Readonly<ToasterProps>) {
  return (
    <LazyMotionProvider>
      <SileoToaster
        position={position}
        options={{
          // The pill is dark in both themes, so what sits on it is on-media.
          fill: "var(--color-toast)",
          // Sileo auto-expands the description panel by default (autopilot).
          // We want the collapsed pill until the user hovers — hover-expansion
          // is built into sileo and unaffected by this flag.
          autopilot: false,
          styles: {
            title: "on-media text-ink-strong! truncate max-w-2xl",
            description: "on-media text-ink-body!",
            badge: "on-media bg-tint!",
            button: "on-media bg-tint! hover:bg-control!",
          },
        }}
      />
    </LazyMotionProvider>
  );
}
