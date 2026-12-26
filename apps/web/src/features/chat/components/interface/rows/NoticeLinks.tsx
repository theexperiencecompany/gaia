import type { NoticeLink } from "@shared/api/generated";
import { ChevronRight } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";

/** The links a notice carries, one button each under its bubble: the brief, its stamps. */
export function NoticeLinks({
  links,
}: Readonly<{ links: readonly NoticeLink[] }>) {
  if (links.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-2 pl-avatar-lane">
      {links.map((link) => (
        <LinkButton
          key={link.url}
          href={link.url}
          variant="default-soft"
          size="sm"
        >
          {link.label}
          <ChevronRight className="size-3.5" aria-hidden="true" />
        </LinkButton>
      ))}
    </div>
  );
}
