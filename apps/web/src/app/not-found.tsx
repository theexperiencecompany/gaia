"use client";

import { Home01Icon } from "@icons";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { defaultFont } from "@/app/fonts";
import { ChevronLeft } from "@/components/shared/icons";
import { RaisedButton } from "@/components/ui/raised-button";
import { THEME_BOOT_SCRIPT } from "@/lib/theme/bootScript";
import { useThemeSync } from "@/lib/theme/theme";

export default function PageNotFound() {
  const router = useRouter();
  useThemeSync();

  return (
    // Renders outside the locale layout, so it carries the theme and font itself.
    <div
      className={`flex h-screen w-screen flex-col items-center justify-center gap-4 bg-linear-to-b from-panel to-sunken ${defaultFont.className}`}
    >
      <script>{THEME_BOOT_SCRIPT}</script>
      <div className="absolute z-0 mx-auto w-full text-center text-watermark font-bold text-ink-strong opacity-3">
        404
      </div>
      <span className="relative z-1 text-center text-6xl font-medium">
        Page Not Found
      </span>
      <span className="relative z-1 text-sm font-light text-ink-muted">
        This page could not be found
      </span>

      <div className="flex items-center gap-3">
        <Link href={"/"}>
          <RaisedButton className="mt-3" tone="neutral">
            <Home01Icon width={18} height={18} color="currentColor" />
            Home
          </RaisedButton>
        </Link>

        <RaisedButton className="mt-3" onClick={() => router.back()}>
          <ChevronLeft width={18} height={18} />
          Go Back
        </RaisedButton>
      </div>
    </div>
  );
}
