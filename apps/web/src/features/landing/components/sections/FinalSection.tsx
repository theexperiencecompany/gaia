import { TwitterIcon } from "@shared/cards/brand-icons";
import Link from "next/link";
import { DiscordIcon, Github, WhatsappIcon } from "@/components/shared/icons";
import { siteConfig } from "@/lib/seo";

import GetStartedButton from "../shared/GetStartedButton";

const SOCIAL_LINKS = [
  { href: siteConfig.links.twitter, label: "GAIA on X", Icon: TwitterIcon },
  {
    href: siteConfig.links.whatsapp,
    label: "GAIA on WhatsApp",
    Icon: WhatsappIcon,
  },
  {
    href: siteConfig.links.discord,
    label: "GAIA on Discord",
    Icon: DiscordIcon,
  },
  { href: siteConfig.links.repo, label: "GAIA on GitHub", Icon: Github },
];

/** The end of every page: no picture of its own, as the footer's valley begins under it and lights it from behind. */
export default function FinalSection() {
  return (
    <section className="flex flex-col items-center px-6 pt-36 pb-10 text-center sm:pt-44">
      <h2 className="title-page">Stop doing everything yourself</h2>
      <p className="mt-5 mb-8 text-balance text-lg text-ink-muted sm:text-xl">
        Join thousands of professionals who gave their grunt work to GAIA.
      </p>
      <GetStartedButton size="lg" text="Get Started" />
      <div className="mt-7 flex items-center gap-5 text-ink-muted">
        {SOCIAL_LINKS.map(({ href, label, Icon }) => (
          <Link
            key={href}
            href={href}
            title={label}
            aria-label={label}
            className="-m-1.5 p-1.5 transition-colors hover:text-ink-strong"
          >
            <Icon width={20} height={20} aria-hidden="true" />
          </Link>
        ))}
      </div>
    </section>
  );
}
