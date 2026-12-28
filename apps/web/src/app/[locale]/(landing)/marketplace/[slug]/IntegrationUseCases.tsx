"use client";

import { CheckmarkCircleIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { PublicIntegrationResponse } from "@/features/integrations/types";

interface IntegrationUseCasesProps {
  readonly integration: PublicIntegrationResponse;
}

export function IntegrationUseCases({ integration }: IntegrationUseCasesProps) {
  const { useCases = [], headline, intro } = integration.content ?? {};
  if (useCases.length === 0) return null;

  return (
    <section
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className: "rounded-4xl space-y-6",
      })}
    >
      <div>
        <h2 className="title-part mb-2">
          {headline ?? "What you can do with GAIA"}
        </h2>
        <p className="text-ink-muted text-sm leading-relaxed">
          {intro ??
            "GAIA connects to it via MCP (Model Context Protocol) and exposes every action as a natural-language command. Tell GAIA what you want and it handles the rest, automatically."}
        </p>
      </div>
      <ul className="space-y-3">
        {useCases.map((useCase) => (
          <li
            key={useCase}
            className="flex items-start gap-3 text-ink-body text-sm"
          >
            <CheckmarkCircleIcon
              className="mt-0.5 flex-shrink-0 h-5 w-5 text-accent"
              aria-hidden="true"
            />
            {useCase}
          </li>
        ))}
      </ul>
    </section>
  );
}
