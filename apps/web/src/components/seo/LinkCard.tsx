import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import { cn } from "@/lib/utils";

interface LinkCardProps {
  readonly href: string;
  readonly title: ReactNode;
  readonly description: ReactNode;
  /** Cap the description at two lines, for text that varies in length. */
  readonly clamp?: boolean;
}

/** A marketing page's link to a related page: a titled card with one short description. */
export function LinkCard({ href, title, description, clamp }: LinkCardProps) {
  return (
    <SiteLink
      href={href}
      className={surfaceVariants({
        className: "rounded-[2rem] group transition-colors hover:bg-card-hover",
      })}
    >
      <h3 className="mb-2 text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
        {title}
      </h3>
      <p
        className={cn(
          "text-sm leading-relaxed text-ink-muted",
          clamp && "line-clamp-2",
        )}
      >
        {description}
      </p>
    </SiteLink>
  );
}
