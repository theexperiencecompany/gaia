"use client";

import { useLayoutEffect } from "react";
import { AREA_ROUTES } from "@/app/styles/generated/areaRoutes";
import { usePathname } from "@/i18n/navigation";

const AREA_LAYER = "area-";

/** The area a sheet declares itself for with `@layer area-<name>;`, or null for one every page uses. */
function areaOfSheet(sheet: CSSStyleSheet): string | null {
  // A browser extension's sheet, or another origin's, refuses to be read.
  if (sheet.href && new URL(sheet.href).origin !== window.location.origin)
    return null;
  for (const rule of sheet.cssRules) {
    if (!(rule instanceof CSSLayerStatementRule)) continue;
    const layer = rule.nameList.find((name) => name.startsWith(AREA_LAYER));
    if (layer) return layer.slice(AREA_LAYER.length);
  }
  return null;
}

export function areaOfPath(pathname: string): string | undefined {
  const [, first = ""] = pathname.split("/");
  return AREA_ROUTES[first] ?? AREA_ROUTES["*"];
}

/**
 * Keeps on only the stylesheet of the area being shown. Each area compiles its own Tailwind
 * utilities, and React leaves a visited page's sheet in place, so an earlier area's
 * `sm:grid-cols-2` could otherwise land after this one's `lg:grid-cols-4` and win.
 */
export function AreaStyles() {
  const pathname = usePathname();
  useLayoutEffect(() => {
    const area = areaOfPath(pathname);
    for (const sheet of document.styleSheets) {
      const own = areaOfSheet(sheet);
      if (own) sheet.disabled = own !== area;
    }
  }, [pathname]);
  return null;
}
