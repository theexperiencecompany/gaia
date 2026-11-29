"use client";

import type { Component } from "@effect/ui";
import {
  FileIconsPage,
  type FileIconsProps,
} from "@heygaia/effect-ui/pages/app/FileIconsPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** `/file-icons`'s static prototype, with the chip removal in its own Model. */
export function EffectFileIconsPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  const props = useMemo<Component.Props<typeof FileIconsPage>>(() => ({}), []);

  return (
    <EffectRoot
      component={FileIconsPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}

export type { FileIconsProps };
