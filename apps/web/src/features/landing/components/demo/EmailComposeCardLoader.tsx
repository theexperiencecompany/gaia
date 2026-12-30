"use client";

import { clientLazy } from "@/lib/clientLazy";

// EmailComposeCard pulls in zod (~260KB), DOMPurify, and the full mail API,
// none needed until the demo renders it.
const EmailComposeCard = clientLazy(() =>
  import("@shared/cards/EmailComposeCard").then((m) => ({
    default: m.EmailComposeCard,
  })),
);

export default EmailComposeCard;
