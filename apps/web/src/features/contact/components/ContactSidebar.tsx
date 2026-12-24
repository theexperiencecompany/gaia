import {
  Calendar01Icon,
  Mail01Icon,
  SquareLock01Icon,
  WavingHand01Icon,
} from "@icons";
import { TwitterIcon } from "@shared/cards/brand-icons";
import {
  DiscordIcon,
  Github,
  LinkedinIcon,
  WhatsappIcon,
} from "@/components/shared/icons";
import {
  CONTACT_CHANNELS,
  CONTACT_SOCIALS,
  type ContactChannelIcon,
  type ContactSocialIcon,
} from "@/features/contact/data/contactChannels";

function ChannelIcon({
  icon,
  className,
  "aria-hidden": ariaHidden,
}: {
  readonly icon: ContactChannelIcon;
  readonly className?: string;
  readonly "aria-hidden"?: boolean;
}) {
  switch (icon) {
    case "mail":
      return <Mail01Icon className={className} aria-hidden={ariaHidden} />;
    case "ceo":
      return (
        <WavingHand01Icon className={className} aria-hidden={ariaHidden} />
      );
    case "security":
      return (
        <SquareLock01Icon className={className} aria-hidden={ariaHidden} />
      );
    case "calendar":
      return <Calendar01Icon className={className} aria-hidden={ariaHidden} />;
  }
}

function SocialIcon({
  icon,
  className,
}: {
  readonly icon: ContactSocialIcon;
  readonly className?: string;
}) {
  switch (icon) {
    case "discord":
      return <DiscordIcon className={className} />;
    case "twitter":
      return <TwitterIcon className={className} />;
    case "github":
      return <Github className={className} />;
    case "whatsapp":
      return <WhatsappIcon className={className} />;
    case "linkedin":
      return <LinkedinIcon className={className} />;
  }
}

export default function ContactSidebar() {
  return (
    <div className="grid gap-10">
      <section aria-labelledby="email-heading">
        <h2
          id="email-heading"
          className="mb-3 text-base font-semibold tracking-tight"
        >
          Get in Touch
        </h2>
        {CONTACT_CHANNELS.map(({ href, label, icon, external }) => (
          <a
            key={label}
            href={href}
            className="text-ink-muted inline-flex items-center gap-2 text-ink-muted hover:underline"
            {...(external
              ? { target: "_blank", rel: "noopener noreferrer" }
              : {})}
          >
            <ChannelIcon icon={icon} className="size-5" aria-hidden />
            {label}
          </a>
        ))}
      </section>

      <section aria-labelledby="follow-heading">
        <h2
          id="follow-heading"
          className="text-base font-semibold tracking-tight"
        >
          Socials
        </h2>
        <div className="mt-3 flex items-center gap-2 text-ink-muted">
          {CONTACT_SOCIALS.map(({ label, href, icon }) => (
            <a
              key={label}
              aria-label={label}
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-foreground"
            >
              <SocialIcon icon={icon} className="size-5" />
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}
