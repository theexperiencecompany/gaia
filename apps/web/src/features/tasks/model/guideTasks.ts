import type { AskDraft } from "@shared/api/generated";

/** What you say in the guide. */
export const SAID = "Get Bright Films to pay invoice 214";

/** What GAIA does about it, one thing after the other. */
export const WORK = [
  "Found the invoice",
  "Saw that it's 12 days late",
  "Wrote Tom a reminder",
] as const;

/** The mail that waits for your yes. */
export const REMINDER: AskDraft = {
  to_name: "Tom Reyes",
  call_name: "Tom",
  to: ["tom@brightfilms.example"],
  cc: [],
  subject: "Invoice 214",
  body: "Hi Tom, invoice 214 was due 12 days ago. When can we expect it?",
  replies: [],
  is_reworded: false,
};
