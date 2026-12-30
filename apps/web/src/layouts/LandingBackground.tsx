"use client";

import { Suspense } from "react";

import { Toaster } from "@/components/ui/Toaster";
import { usePublicSiteRefusals } from "@/hooks/api/usePublicSiteRefusals";
import GlobalAuth from "@/hooks/providers/GlobalAuth";
import GlobalInterceptor from "@/hooks/providers/GlobalInterceptor";

/** What the public site runs without showing: the session, results of a connect, and toasts. */
export default function LandingBackground() {
  usePublicSiteRefusals();

  return (
    <>
      {/* First, so its settings are in place before anything below raises a toast. */}
      <Toaster position="bottom-right" />
      <Suspense fallback={null}>
        <GlobalAuth />
        <GlobalInterceptor />
      </Suspense>
    </>
  );
}
