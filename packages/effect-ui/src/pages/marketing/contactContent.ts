/**
 * Copy, links and validation for `/contact`, copied from
 * `apps/web/src/features/contact/**` and
 * `apps/web/src/features/support/constants/supportConstants.ts` so the Effect
 * page and the React route it replaces cannot drift.
 */

export const SUPPORT_REQUEST_TYPES = {
  SUPPORT: "support",
  FEATURE: "feature",
} as const;

export type SupportRequestType =
  (typeof SUPPORT_REQUEST_TYPES)[keyof typeof SUPPORT_REQUEST_TYPES];

export const SUPPORT_REQUEST_TYPE_LABELS: Readonly<
  Record<SupportRequestType, string>
> = {
  [SUPPORT_REQUEST_TYPES.SUPPORT]: "Support Request",
  [SUPPORT_REQUEST_TYPES.FEATURE]: "Feature Request",
};

export const isSupportRequestType = (
  value: string,
): value is SupportRequestType =>
  value === SUPPORT_REQUEST_TYPES.SUPPORT ||
  value === SUPPORT_REQUEST_TYPES.FEATURE;

export const CONTACT_FORM_MESSAGES = {
  INVALID_EMAIL: "Enter a valid email address so we can reply",
  VERIFICATION_FAILED:
    "We could not verify that you are human. Reload the page and try again.",
  NOT_CONFIGURED:
    "The contact form is unavailable right now. Use one of the email addresses on this page instead.",
} as const;

export const FORM_VALIDATION = {
  MIN_TITLE_LENGTH: 5,
  MIN_DESCRIPTION_LENGTH: 20,
  MAX_TITLE_LENGTH: 200,
  MAX_DESCRIPTION_LENGTH: 2000,
} as const;

/** `TOAST_MESSAGES` from the React form's submit hook. */
export const TOAST_MESSAGES = {
  SUCCESS: "Thanks for reaching out! We'll get back to you soon.",
  VALIDATION_ERROR: "Please fill in all fields",
  TITLE_TOO_SHORT: `Title must be at least ${FORM_VALIDATION.MIN_TITLE_LENGTH} characters long`,
  DESCRIPTION_TOO_SHORT: `Description must be at least ${FORM_VALIDATION.MIN_DESCRIPTION_LENGTH} characters long`,
  GENERIC_ERROR: "Something went wrong. Please try again.",
} as const;

/** `z.email()` from the React hook, verbatim. */
const EMAIL_PATTERN =
  /^(?:[A-Za-z0-9_'+\-]+\.)*[A-Za-z0-9_'+\-]*[A-Za-z0-9_+-]@(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z]{2,}$/;

/** The inline error for an email field value, or null when it is a valid address. */
export const validateEmail = (value: string): string | null =>
  EMAIL_PATTERN.test(value.trim()) ? null : CONTACT_FORM_MESSAGES.INVALID_EMAIL;

export type ContactIconName =
  | "mail"
  | "waving"
  | "lock"
  | "calendar"
  | "discord"
  | "twitter"
  | "github"
  | "whatsapp"
  | "linkedin";

export interface ContactEmailLink {
  readonly href: string;
  readonly label: string;
  readonly icon: ContactIconName;
  readonly external?: boolean;
}

/** `ContactSidebar`'s `emailLinks`. */
export const CONTACT_EMAIL_LINKS: readonly ContactEmailLink[] = [
  {
    href: "mailto:contact@heygaia.io",
    label: "contact@heygaia.io",
    icon: "mail",
  },
  {
    href: "mailto:ceo@heygaia.io",
    label: "ceo@heygaia.io",
    icon: "waving",
  },
  {
    href: "mailto:security@heygaia.io",
    label: "security@heygaia.io",
    icon: "lock",
  },
  {
    href: "https://cal.com/aryanranderiya",
    label: "Book a call",
    icon: "calendar",
    external: true,
  },
];

export interface ContactSocialLink {
  readonly ariaLabel: string;
  readonly href: string;
  readonly icon: ContactIconName;
}

/** `ContactSidebar`'s `socialLinks`, with `siteConfig.links` inlined. */
export const CONTACT_SOCIAL_LINKS: readonly ContactSocialLink[] = [
  {
    ariaLabel: "Discord",
    href: "https://discord.heygaia.io",
    icon: "discord",
  },
  {
    ariaLabel: "Twitter",
    href: "https://x.com/trygaia",
    icon: "twitter",
  },
  {
    ariaLabel: "GitHub",
    href: "https://github.com/theexperiencecompany/gaia",
    icon: "github",
  },
  {
    ariaLabel: "WhatsApp",
    href: "https://whatsapp.heygaia.io",
    icon: "whatsapp",
  },
  {
    ariaLabel: "LinkedIn",
    href: "https://www.linkedin.com/company/heygaia",
    icon: "linkedin",
  },
];
