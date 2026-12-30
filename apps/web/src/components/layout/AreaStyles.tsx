"use client";

import { useLayoutEffect, useRef } from "react";
import { usePathname } from "@/i18n/navigation";
import { areaOfPath } from "@/lib/areaOfPath";

const AREA_LAYER = "area-";

// Each CSSStyleSheet's area layer is immutable after load; caching avoids
// walking thousands of Tailwind cssRules on every client-side navigation.
const sheetAreaCache = new WeakMap<CSSStyleSheet, string | null>();

/** The area a sheet declares itself for with `@layer area-<name>;`, or null for one every page uses. */
function areaOfSheet(sheet: CSSStyleSheet): string | null {
  if (sheetAreaCache.has(sheet)) {
    return sheetAreaCache.get(sheet) ?? null;
  }
  // A browser extension's sheet, or another origin's, refuses to be read.
  if (sheet.href && new URL(sheet.href).origin !== window.location.origin) {
    sheetAreaCache.set(sheet, null);
    return null;
  }
  let found: string | null = null;
  for (const rule of sheet.cssRules) {
    if (!(rule instanceof CSSLayerStatementRule)) continue;
    const layer = rule.nameList.find((name) => name.startsWith(AREA_LAYER));
    if (layer) {
      found = layer.slice(AREA_LAYER.length);
      break;
    }
  }
  sheetAreaCache.set(sheet, found);
  return found;
}

/**
 * Keeps on only the stylesheet of the area being shown. Each area compiles its own Tailwind
 * utilities, and React leaves a visited page's sheet in place, so an earlier area's
 * `sm:grid-cols-2` could otherwise land after this one's `lg:grid-cols-4` and win.
 */
export function AreaStyles() {
  const pathname = usePathname();
  const prevStateRef = useRef<{
    area: string | undefined;
    sheetCount: number;
  } | null>(null);
  useLayoutEffect(() => {
    const area = areaOfPath(pathname);
    const sheetCount = document.styleSheets.length;
    const prev = prevStateRef.current;
    if (prev !== null && prev.area === area && prev.sheetCount === sheetCount) {
      return;
    }
    prevStateRef.current = { area, sheetCount };
    for (const sheet of document.styleSheets) {
      const own = areaOfSheet(sheet);
      if (own) sheet.disabled = own !== area;
    }
  }, [pathname]);
  return null;
}
