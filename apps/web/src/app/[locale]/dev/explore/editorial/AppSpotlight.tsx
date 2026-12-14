"use client";

import type { ReactNode } from "react";

import { LinkButton } from "@/components/shared/LinkButton";
import type { Template } from "../templateModel";
import { UseCaseCard } from "./UseCaseCard";

/**
 * An app beside what GAIA does in it: its logo and a count on one line, then its
 * use-cases as a row of cards you can scroll. The link opens the app's own page.
 */
export function AppSpotlight({
  icon,
  name,
  href,
  templates,
}: {
  icon: ReactNode;
  name: string;
  /** The app's page; unset for the row of things that need no app. */
  href?: string;
  templates: Template[];
}) {
  const count = templates.length;
  return (
    <section aria-label={name} className="space-y-3">
      <div className="flex items-center gap-3 px-2">
        <span className="flex size-8 items-center justify-center">{icon}</span>
        <h3 className="text-[17px] font-semibold tracking-[-0.015em] text-zinc-50">
          {name}
        </h3>
        <span className="text-sm text-zinc-500">
          {count === 1 ? "1 thing GAIA does" : `${count} things GAIA does`}
        </span>
        {href && (
          <LinkButton
            href={href}
            size="sm"
            variant="quiet"
            tone="faint"
            hoverTone="bright"
            inset="tight"
            className="ml-auto h-8 min-w-0 text-[13px]"
          >
            See app
          </LinkButton>
        )}
      </div>
      <ul className="no-scrollbar -mx-5 flex snap-x gap-2 overflow-x-auto px-5 sm:mx-0 sm:px-0">
        {templates.map((template) => (
          <li key={template.data.id} className="w-72 shrink-0 snap-start">
            <UseCaseCard template={template} />
          </li>
        ))}
      </ul>
    </section>
  );
}
