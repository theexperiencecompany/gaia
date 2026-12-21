/** Contact channels shared by the contact page sidebar and its markdown variant. */

import { siteConfig } from "@/lib/seo";

export type ContactChannelIcon = "mail" | "ceo" | "security" | "calendar";
export type ContactSocialIcon =
  | "discord"
  | "twitter"
  | "github"
  | "whatsapp"
  | "linkedin";

export interface ContactChannel {
  readonly href: string;
  readonly label: string;
  readonly icon: ContactChannelIcon;
  readonly external?: boolean;
}

export const CONTACT_CHANNELS: readonly ContactChannel[] = [
  {
    href: "mailto:contact@heygaia.io",
    label: "contact@heygaia.io",
    icon: "mail",
  },
  { href: "mailto:ceo@heygaia.io", label: "ceo@heygaia.io", icon: "ceo" },
  {
    href: "mailto:security@heygaia.io",
    label: "security@heygaia.io",
    icon: "security",
  },
  {
    href: "https://cal.com/aryanranderiya",
    label: "Book a call",
    icon: "calendar",
    external: true,
  },
];

export const CONTACT_SOCIALS: readonly {
  readonly label: string;
  readonly href: string;
  readonly icon: ContactSocialIcon;
}[] = [
  { label: "Discord", href: siteConfig.links.discord, icon: "discord" },
  { label: "Twitter", href: siteConfig.links.twitter, icon: "twitter" },
  { label: "GitHub", href: siteConfig.links.repo, icon: "github" },
  { label: "WhatsApp", href: siteConfig.links.whatsapp, icon: "whatsapp" },
  { label: "LinkedIn", href: siteConfig.links.linkedin, icon: "linkedin" },
];
