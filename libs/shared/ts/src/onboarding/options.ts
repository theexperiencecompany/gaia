/**
 * The onboarding option lists, `as const` so their values are a compile-time
 * union (`./options.types.ts`): a need added here without a chip style, or a
 * style for a need that no longer exists, fails to compile.
 */

import needLabels from "../../../onboarding-needs.json" with { type: "json" };
import type { HeardFrom } from "../api/generated";
import { PROFESSIONS } from "../constants/preferences";
import type { NeedOption } from "./types";

export const professionOptions = PROFESSIONS;

/**
 * Q2 options everyone sees: pains in the user's words, each a different job
 * GAIA can start on. Labels live in `libs/shared/onboarding-needs.json`, which
 * the API's emails read too. `value` mirrors the backend `OnboardingNeed` StrEnum
 * (`apps/api/app/models/user_models.py`) one-for-one — the API rejects
 * anything outside that set, so the two lists must stay in lockstep. The
 * first-person phrasing lives in `first_message.py` next to the enum.
 */
export const needOptions = [
  { value: "inbox", label: needLabels.inbox },
  { value: "calendar", label: needLabels.calendar },
  { value: "mornings", label: needLabels.mornings },
  { value: "reminders", label: needLabels.reminders },
  { value: "grunt_work", label: needLabels.grunt_work },
  { value: "tools", label: needLabels.tools },
] as const satisfies readonly NeedOption[];

/**
 * Two extra pains per Q1 role, shown first and marked as personalised. Keys
 * are `professionOptions` values; mirrors `ROLE_NEEDS` on the API, which
 * rejects a role need sent with a different profession.
 */
export const roleNeedOptions = {
  founder: [
    { value: "founder_team_updates", label: needLabels.founder_team_updates },
    { value: "founder_competitors", label: needLabels.founder_competitors },
  ],
  executive: [
    { value: "executive_reports", label: needLabels.executive_reports },
    { value: "executive_decisions", label: needLabels.executive_decisions },
  ],
  sales: [
    { value: "sales_leads", label: needLabels.sales_leads },
    { value: "sales_call_research", label: needLabels.sales_call_research },
  ],
  product: [
    { value: "product_feedback", label: needLabels.product_feedback },
    { value: "product_specs", label: needLabels.product_specs },
  ],
  marketing: [
    { value: "marketing_content", label: needLabels.marketing_content },
    { value: "marketing_reports", label: needLabels.marketing_reports },
  ],
  engineering: [
    { value: "engineering_prs", label: needLabels.engineering_prs },
    {
      value: "engineering_notifications",
      label: needLabels.engineering_notifications,
    },
  ],
  finance: [
    { value: "finance_numbers", label: needLabels.finance_numbers },
    { value: "finance_reports", label: needLabels.finance_reports },
  ],
  creative: [
    { value: "creative_revisions", label: needLabels.creative_revisions },
    { value: "creative_deadlines", label: needLabels.creative_deadlines },
  ],
  student: [
    { value: "student_assignments", label: needLabels.student_assignments },
    { value: "student_exams", label: needLabels.student_exams },
  ],
} as const satisfies Partial<
  Record<(typeof professionOptions)[number]["value"], readonly NeedOption[]>
>;

/**
 * Q3, one pick: where the user first heard about GAIA. `value` is the API's
 * `HeardFrom` enum, so a source the API would reject cannot be listed.
 */
export const heardFromOptions = [
  { value: "friend", label: "Friend or colleague" },
  { value: "twitter", label: "X (Twitter)" },
  { value: "linkedin", label: "LinkedIn" },
  { value: "youtube", label: "YouTube" },
  { value: "tiktok", label: "TikTok" },
  { value: "instagram", label: "Instagram" },
  { value: "reddit", label: "Reddit" },
  { value: "product_hunt", label: "Product Hunt" },
  { value: "hacker_news", label: "Hacker News" },
  { value: "google", label: "Google search" },
  { value: "ai_assistant", label: "ChatGPT or another AI" },
  { value: "newsletter", label: "Newsletter or blog" },
  { value: "podcast", label: "Podcast" },
  { value: "github", label: "GitHub" },
  { value: "discord", label: "Discord" },
  { value: "somewhere_else", label: "Somewhere else" },
] as const satisfies readonly { value: HeardFrom; label: string }[];

/** Q2's catch-all. Not a backend need: it opens a field whose text is sent as
 * `other_need`, so this value never lands in `selectedNeeds`. */
export const OTHER_NEED = "something_else";
