/**
 * Icon and pastel tint for each onboarding option chip, keyed by the option
 * `value` in `professionOptions` / `needOptions` / `heardFromOptions`. Tints are whole class
 * strings so Tailwind can see them; a chip lifts to the solid tint when picked.
 */

import {
  AiChat02Icon,
  AlarmClockIcon,
  Analytics01Icon,
  Award01Icon,
  BookOpen01Icon,
  Briefcase01Icon,
  Calendar01Icon,
  ChartBarLineIcon,
  ChartIncreaseIcon,
  CheckListIcon,
  CodeIcon,
  Comment01Icon,
  DiscordIcon,
  File01Icon,
  Flag01Icon,
  GithubIcon,
  GitPullRequestIcon,
  GoogleIcon,
  HourglassIcon,
  InboxIcon,
  InstagramIcon,
  Layers01Icon,
  Linkedin01Icon,
  Megaphone01Icon,
  Message01Icon,
  Mortarboard01Icon,
  News01Icon,
  NewTwitterIcon,
  Notification01Icon,
  PaintBoardIcon,
  PencilEdit01Icon,
  PencilEdit02Icon,
  PodcastIcon,
  PuzzleIcon,
  RedditIcon,
  Rocket01Icon,
  Search01Icon,
  SparklesIcon,
  SunriseIcon,
  Target01Icon,
  TaskEdit01Icon,
  TelescopeIcon,
  TiktokIcon,
  UserCheck01Icon,
  UserGroupIcon,
  UserLove01Icon,
  UserMultipleIcon,
  WorkflowSquare01Icon,
  YoutubeIcon,
} from "@icons";
import type { OptionValue } from "../onboarding/options.types";

export type OptionHue =
  | "red"
  | "yellow"
  | "green"
  | "violet"
  | "pink"
  | "blue"
  | "orange"
  | "teal"
  | "indigo"
  | "fuchsia";

export interface OptionTint {
  /** Names the colour, for the phone, whose picked look is its own. */
  hue: OptionHue;
  /** Resting look: translucent pastel fill, tinted text and icon. Solid in light: a see-through pastel is mud on the blue. */
  idle: string;
  /** Picked look: solid pastel fill, dark text and icon. */
  active: string;
}

const TINTS = {
  red: {
    hue: "red",
    idle: "bg-tag-red-soft text-tag-red",
    active: "bg-tag-red text-on-bright",
  },
  yellow: {
    hue: "yellow",
    idle: "bg-tag-yellow-soft text-tag-yellow",
    active: "bg-tag-yellow text-on-bright",
  },
  green: {
    hue: "green",
    idle: "bg-tag-green-soft text-tag-green",
    active: "bg-tag-green text-on-bright",
  },
  violet: {
    hue: "violet",
    idle: "bg-tag-violet-soft text-tag-violet",
    active: "bg-tag-violet text-on-bright",
  },
  pink: {
    hue: "pink",
    idle: "bg-tag-pink-soft text-tag-pink",
    active: "bg-tag-pink text-on-bright",
  },
  blue: {
    hue: "blue",
    idle: "bg-tag-blue-soft text-tag-blue",
    active: "bg-tag-blue text-on-bright",
  },
  orange: {
    hue: "orange",
    idle: "bg-tag-orange-soft text-tag-orange",
    active: "bg-tag-orange text-on-bright",
  },
  teal: {
    hue: "teal",
    idle: "bg-tag-teal-soft text-tag-teal",
    active: "bg-tag-teal text-on-bright",
  },
  indigo: {
    hue: "indigo",
    idle: "bg-tag-indigo-soft text-tag-indigo",
    active: "bg-tag-indigo text-on-bright",
  },
  fuchsia: {
    hue: "fuchsia",
    idle: "bg-tag-fuchsia-soft text-tag-fuchsia",
    active: "bg-tag-fuchsia text-on-bright",
  },
} satisfies { [Hue in OptionHue]: OptionTint & { hue: Hue } };

export interface OptionStyle {
  icon: typeof SparklesIcon;
  tint: OptionTint;
}

export const OPTION_STYLE: Record<OptionValue, OptionStyle> = {
  // professions
  founder: { icon: Rocket01Icon, tint: TINTS.red },
  executive: { icon: Briefcase01Icon, tint: TINTS.yellow },
  sales: { icon: UserMultipleIcon, tint: TINTS.green },
  product: { icon: PuzzleIcon, tint: TINTS.violet },
  creative: { icon: PaintBoardIcon, tint: TINTS.pink },
  engineering: { icon: CodeIcon, tint: TINTS.blue },
  marketing: { icon: Megaphone01Icon, tint: TINTS.orange },
  finance: { icon: ChartIncreaseIcon, tint: TINTS.teal },
  student: { icon: Mortarboard01Icon, tint: TINTS.indigo },
  other: { icon: SparklesIcon, tint: TINTS.fuchsia },

  // needs
  inbox: { icon: InboxIcon, tint: TINTS.blue },
  calendar: { icon: Calendar01Icon, tint: TINTS.violet },
  mornings: { icon: SunriseIcon, tint: TINTS.yellow },
  reminders: { icon: AlarmClockIcon, tint: TINTS.green },
  grunt_work: { icon: WorkflowSquare01Icon, tint: TINTS.orange },
  tools: { icon: Layers01Icon, tint: TINTS.teal },
  something_else: { icon: PencilEdit01Icon, tint: TINTS.indigo },

  // role needs
  founder_team_updates: { icon: UserGroupIcon, tint: TINTS.red },
  founder_competitors: { icon: TelescopeIcon, tint: TINTS.fuchsia },
  executive_reports: { icon: File01Icon, tint: TINTS.yellow },
  executive_decisions: { icon: Flag01Icon, tint: TINTS.red },
  sales_leads: { icon: Target01Icon, tint: TINTS.green },
  sales_call_research: { icon: Search01Icon, tint: TINTS.teal },
  product_feedback: { icon: Comment01Icon, tint: TINTS.violet },
  product_specs: { icon: TaskEdit01Icon, tint: TINTS.pink },
  marketing_content: { icon: PencilEdit02Icon, tint: TINTS.orange },
  marketing_reports: { icon: ChartBarLineIcon, tint: TINTS.yellow },
  engineering_prs: { icon: GitPullRequestIcon, tint: TINTS.blue },
  engineering_notifications: { icon: Notification01Icon, tint: TINTS.red },
  finance_numbers: { icon: UserCheck01Icon, tint: TINTS.teal },
  finance_reports: { icon: Analytics01Icon, tint: TINTS.green },
  creative_revisions: { icon: Message01Icon, tint: TINTS.pink },
  creative_deadlines: { icon: HourglassIcon, tint: TINTS.orange },
  student_assignments: { icon: CheckListIcon, tint: TINTS.indigo },
  student_exams: { icon: BookOpen01Icon, tint: TINTS.violet },

  // where they heard about GAIA
  friend: { icon: UserLove01Icon, tint: TINTS.red },
  twitter: { icon: NewTwitterIcon, tint: TINTS.blue },
  linkedin: { icon: Linkedin01Icon, tint: TINTS.indigo },
  youtube: { icon: YoutubeIcon, tint: TINTS.red },
  tiktok: { icon: TiktokIcon, tint: TINTS.fuchsia },
  instagram: { icon: InstagramIcon, tint: TINTS.pink },
  reddit: { icon: RedditIcon, tint: TINTS.orange },
  product_hunt: { icon: Award01Icon, tint: TINTS.yellow },
  hacker_news: { icon: Comment01Icon, tint: TINTS.orange },
  google: { icon: GoogleIcon, tint: TINTS.green },
  ai_assistant: { icon: AiChat02Icon, tint: TINTS.teal },
  newsletter: { icon: News01Icon, tint: TINTS.violet },
  podcast: { icon: PodcastIcon, tint: TINTS.yellow },
  github: { icon: GithubIcon, tint: TINTS.blue },
  discord: { icon: DiscordIcon, tint: TINTS.indigo },
  somewhere_else: { icon: SparklesIcon, tint: TINTS.fuchsia },
};
