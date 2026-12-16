import { Link } from "@heroui/react";
import { ArrowRight01Icon } from "@icons";
import type { NoticeLink } from "@shared/api/generated";

/** The links a notice carries, one button each under its bubble: the brief, its stamps. */
export function NoticeLinks({
  links,
}: Readonly<{ links: readonly NoticeLink[] }>) {
  if (links.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-2 pl-10.75">
      {links.map((link) => (
        <Link
          key={link.url}
          href={link.url}
          className="rounded-2xl bg-zinc-800 px-3 py-1.5 text-sm text-zinc-200 no-underline"
        >
          {link.label}
          <ArrowRight01Icon className="ml-1 size-3.5" />
        </Link>
      ))}
    </div>
  );
}
