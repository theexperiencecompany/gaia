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
export function Toaster({ position = "top-right" }: ToasterProps) {
  return (
    <LazyMotionProvider>
      <SileoToaster
        position={position}
        options={{
          fill: "#262626",
          // Sileo auto-expands the description panel by default (autopilot).
          // We want the collapsed pill until the user hovers — hover-expansion
          // is built into sileo and unaffected by this flag.
          autopilot: false,
          styles: {
            title: "on-media text-white! truncate max-w-2xl",
            description: "on-media text-white/75!",
            badge: "on-media bg-white/10!",
            button: "on-media bg-white/10! hover:bg-white/15!",
          },
        }}
      />
    </LazyMotionProvider>
  );
}
