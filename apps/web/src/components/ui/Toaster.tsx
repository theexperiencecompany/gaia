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
            title: "text-ink-strong! truncate max-w-2xl",
            description: "text-ink-body!",
            badge: "bg-tint!",
            button: "bg-tint! hover:bg-tint!",
          },
        }}
      />
    </LazyMotionProvider>
  );
}
