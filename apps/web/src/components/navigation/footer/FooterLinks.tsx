import { SiteLink } from "@/components/seo/SiteLink";
import { footerSections } from "@/config/appConfig";

export function FooterLinks() {
  return (
    <div className="mx-auto grid max-w-6xl grid-cols-2 gap-x-6 gap-y-10 sm:grid-cols-3 lg:grid-cols-5">
      {footerSections.map(({ title, links }) => (
        <div key={title}>
          <p className="mb-3 font-serif text-lg font-semibold tracking-[-0.01em] text-ink-strong">
            {title}
          </p>
          <ul>
            {links.map(({ href, label, external, ariaLabel }) => (
              <li key={href}>
                <SiteLink
                  href={href}
                  prefetch={false}
                  target={external ? "_blank" : undefined}
                  rel={external ? "noopener noreferrer" : undefined}
                  aria-label={ariaLabel}
                  className="block w-max py-1 text-[15px] text-ink transition-colors hover:text-ink-strong"
                >
                  {label}
                </SiteLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
