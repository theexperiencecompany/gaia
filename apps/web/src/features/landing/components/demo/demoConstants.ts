import type { EmailComposeCard } from "@shared/api/generated";

export const tx = { duration: 0.18, ease: [0.32, 0.72, 0, 1] } as const;

export const FOUNDER_EMAIL: EmailComposeCard = {
  to: ["investors@sequoia.com"],
  subject: "Q4 Update from GAIA: 3x MRR, $2.1M ARR, Series A Prep",
  body: `Hi all,

Q4 Update: November 2025

→ MRR: $175K (+3x QoQ)
→ ARR: $2.1M run rate
→ DAU: 14,200 (+180% since last update)
→ Churn: 2.1% (down from 4.8%)

Heading into Series A. Happy to connect this week.

Best,
Aryan`,
  thread_id: "demo-founder",
  cc: [],
  bcc: [],
  is_html: null,
  attachments: [],
  draft_id: null,
  open_url: null,
};
