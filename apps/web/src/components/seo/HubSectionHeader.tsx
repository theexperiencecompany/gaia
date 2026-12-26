import { SiteLink } from "@/components/seo/SiteLink";

interface HubSectionHeaderProps {
  readonly title: string;
  /** To the page listing all of this section. */
  readonly link?: { readonly href: string; readonly label: string };
}

/** The heading over one group of cards on a list page. */
export function HubSectionHeader({ title, link }: HubSectionHeaderProps) {
  return (
    <div className="mb-8 text-center">
      <h2 className="title-section">{title}</h2>
      {link && (
        <SiteLink
          href={link.href}
          className="mt-3 inline-block text-ink-muted underline underline-offset-4 hover:text-ink"
        >
          {link.label}
        </SiteLink>
      )}
    </div>
  );
}
