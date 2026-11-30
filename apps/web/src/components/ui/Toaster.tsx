"use client";

import {
  TOAST_EVENT,
  type ToastDetail,
} from "@heygaia/effect-ui/services/toastEvents";
import { useEffect } from "react";
import { type SileoPosition, Toaster as SileoToaster } from "sileo";
import { toast } from "@/lib/toast";

export interface ToasterProps {
  position?: SileoPosition;
}

/**
 * App-wide Toaster configured with dark theme defaults.
 */
export function Toaster({ position = "top-right" }: ToasterProps) {
  // Effect pages cannot import the React toast API; they report a toast as a
  // document event instead (see services/toastEvents.ts).
  useEffect(() => {
    const onToast = (event: Event) => {
      const detail = (event as CustomEvent<ToastDetail>).detail;
      if (detail === undefined) return;
      toast[detail.kind](detail.message);
    };
    document.addEventListener(TOAST_EVENT, onToast);
    return () => document.removeEventListener(TOAST_EVENT, onToast);
  }, []);

  return (
    <SileoToaster
      position={position}
      options={{
        fill: "#262626",
        // Sileo auto-expands the description panel by default (autopilot).
        // We want the collapsed pill until the user hovers — hover-expansion
        // is built into sileo and unaffected by this flag.
        autopilot: false,
        styles: {
          title: "text-white! truncate max-w-2xl",
          description: "text-white/75!",
          badge: "bg-white/10!",
          button: "bg-white/10! hover:bg-white/15!",
        },
      }}
    />
  );
}
