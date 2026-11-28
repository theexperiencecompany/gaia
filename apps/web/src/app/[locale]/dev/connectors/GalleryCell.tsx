"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import { QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { type CellScript, useCellScript } from "./useCellScript";
import { useFixtureQueryClient } from "./useFixtureQueryClient";

interface GalleryCellProps {
  component: string;
  state: string;
  integrations?: MyIntegrationItem[];
  script?: CellScript;
  children: ReactNode;
}

/** One component in one state, on a query cache of its own. */
export function GalleryCell({
  component,
  state,
  integrations = [],
  script,
  children,
}: GalleryCellProps) {
  const client = useFixtureQueryClient(integrations);
  const ref = useCellScript(script);
  return (
    <figure className="flex min-w-0 flex-col gap-2" data-gallery-cell={state}>
      <figcaption className="font-mono text-[11px] text-zinc-500">
        <span className="text-zinc-300">{component}</span> / {state}
      </figcaption>
      <QueryClientProvider client={client}>
        <div ref={ref}>{children}</div>
      </QueryClientProvider>
    </figure>
  );
}

interface GallerySectionProps {
  id: string;
  title: string;
  note?: string;
  children: ReactNode;
}

export function GallerySection({
  id,
  title,
  note,
  children,
}: GallerySectionProps) {
  return (
    <section
      id={id}
      className="flex flex-col gap-5 py-8"
      data-gallery-section={id}
    >
      <div>
        <h2 className="text-lg font-semibold text-zinc-100">{title}</h2>
        {note && <p className="mt-1 text-sm text-zinc-400">{note}</p>}
      </div>
      {children}
    </section>
  );
}
