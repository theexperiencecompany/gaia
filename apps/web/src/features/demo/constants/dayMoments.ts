/**
 * One moment of a GAIA day per onboarding pain: when it lands, what GAIA says
 * on chat, and the minutes a week it takes off the user's plate. Keyed by the
 * API's need enum, so a pain added there fails to compile until it has a
 * moment here. Minutes are conservative estimates of time spent by hand on the
 * task the moment replaces; the page labels them as estimates.
 */

import type { OnboardingNeed } from "@shared/api/generated";

type Line = readonly [from: "me" | "them", text: string];

export interface DayMoment {
  /** 24-hour "HH:MM"; the day plays in this order. */
  time: string;
  title: string;
  minutesPerWeek: number;
  lines: readonly Line[];
}

export const DAY_MOMENTS = {
  mornings: {
    time: "07:45",
    title: "Morning briefing",
    minutesPerWeek: 150,
    lines: [
      [
        "them",
        "Morning. 3 meetings today, 2 emails need you, and your 4pm sent the agenda.",
      ],
      ["them", "Everything else I handled overnight."],
    ],
  },
  inbox: {
    time: "08:30",
    title: "Inbox sorted",
    minutesPerWeek: 420,
    lines: [
      [
        "them",
        "Cleared 46 emails. 3 need a reply, I drafted all three in your tone.",
      ],
      ["me", "send the first two"],
      ["them", "Sent. The third waits for the numbers you're getting at 2."],
    ],
  },
  calendar: {
    time: "09:50",
    title: "Meeting prep",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "Your 10am is with Maya from Northwind. Last thread, open questions and her new role are in the invite.",
      ],
      ["me", "perfect, anything I promised her?"],
      ["them", "The pricing sheet. It's attached and ready to share."],
    ],
  },
  reminders: {
    time: "12:15",
    title: "Nothing slips",
    minutesPerWeek: 120,
    lines: [
      [
        "them",
        'You told Sam you\'d send the contract "by lunch". Want me to send it now?',
      ],
      ["me", "yes please"],
      ["them", "Sent, and I'll tell you when he signs."],
    ],
  },
  grunt_work: {
    time: "14:00",
    title: "Weekly chores done",
    minutesPerWeek: 300,
    lines: [
      [
        "them",
        "The weekly spreadsheet is updated, invoices are filed and the team digest went out.",
      ],
      ["me", "that used to take my whole afternoon"],
      ["them", "Now it takes none of it. Same time next week."],
    ],
  },
  tools: {
    time: "16:30",
    title: "One place for everything",
    minutesPerWeek: 180,
    lines: [
      ["me", "what changed in slack, notion and linear today?"],
      [
        "them",
        "Two decisions in Slack, one spec updated in Notion, three tickets closed. One needs your review.",
      ],
    ],
  },
  founder_team_updates: {
    time: "11:00",
    title: "Team updates, collected",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "All 6 leads posted their weekly update. Summary: hiring on track, launch slips 2 days.",
      ],
      ["me", "who's blocked?"],
      ["them", "Priya, waiting on legal. I nudged them for her."],
    ],
  },
  founder_competitors: {
    time: "08:05",
    title: "Competitor watch",
    minutesPerWeek: 150,
    lines: [
      [
        "them",
        "Your biggest competitor changed pricing overnight and launched a free tier.",
      ],
      [
        "them",
        "One-paragraph take and what it means for you is in your inbox.",
      ],
    ],
  },
  executive_reports: {
    time: "08:15",
    title: "Reports, read for you",
    minutesPerWeek: 240,
    lines: [
      [
        "them",
        "4 reports landed overnight. The short version: revenue up 4%, churn flat, support backlog up.",
      ],
      ["me", "what's behind the backlog?"],
      ["them", "A billing bug from Tuesday. Fix ships today."],
    ],
  },
  executive_decisions: {
    time: "10:30",
    title: "Decisions, lined up",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "3 decisions are waiting on you. Each one has the options side by side.",
      ],
      ["me", "approve the vendor, push hiring to next week"],
      ["them", "Done. Both teams have your answer."],
    ],
  },
  sales_leads: {
    time: "09:15",
    title: "Leads kept warm",
    minutesPerWeek: 240,
    lines: [
      [
        "them",
        "2 leads went quiet this week. I drafted follow-ups, warm not pushy.",
      ],
      ["me", "send both"],
      ["them", "Sent. I'll flag you the second either one replies."],
    ],
  },
  sales_call_research: {
    time: "10:45",
    title: "Call research done",
    minutesPerWeek: 300,
    lines: [
      [
        "them",
        "Research for all 4 calls today is ready, one screen each. Acme just raised a Series A.",
      ],
      ["me", "who's joining from acme?"],
      ["them", "Their CTO. His background is in your notes."],
    ],
  },
  product_feedback: {
    time: "09:30",
    title: "Feedback, grouped",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "14 pieces of feedback came in. 3 are the same onboarding bug, I grouped them.",
      ],
      ["me", "file it as high"],
      ["them", "Filed and tagged. I'll tell you when it ships."],
    ],
  },
  product_specs: {
    time: "13:30",
    title: "First draft of the spec",
    minutesPerWeek: 240,
    lines: [
      [
        "them",
        "The export spec is drafted from your notes and last week's calls. Scope needs your eyes.",
      ],
      ["me", "cut the csv part for v1"],
      ["them", "Cut, and moved to the v2 list."],
    ],
  },
  marketing_content: {
    time: "11:30",
    title: "Content on schedule",
    minutesPerWeek: 300,
    lines: [
      [
        "them",
        "This week's 3 posts are drafted from the launch notes, ready for your edit.",
      ],
      ["me", "schedule them for tue, wed, fri"],
      ["them", "Scheduled. I'll send you the numbers each evening."],
    ],
  },
  marketing_reports: {
    time: "15:00",
    title: "Report, built for you",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "The weekly campaign report is done. Paid is down 8%, organic up 20%.",
      ],
      ["me", "send it to the team"],
      ["them", "Sent with a two-line summary on top."],
    ],
  },
  engineering_prs: {
    time: "10:00",
    title: "PRs, triaged",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "3 PRs wait on you. One is a one-line fix, one blocks the release.",
      ],
      ["me", "summarise the release one"],
      ["them", "Moves auth to the new client. Tests pass, one open question."],
    ],
  },
  engineering_notifications: {
    time: "12:45",
    title: "Only the pings that matter",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "112 notifications since 9. 2 need you: a failing deploy and a question from design.",
      ],
      ["me", "what's failing?"],
      ["them", "A flaky test. I re-ran it, it's green now."],
    ],
  },
  finance_numbers: {
    time: "11:15",
    title: "Numbers, chased",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "3 of 5 teams sent their numbers. I reminded the other two, politely.",
      ],
      ["me", "who's late?"],
      ["them", "Ops and marketing. Both promised by 3."],
    ],
  },
  finance_reports: {
    time: "16:00",
    title: "The weekly report",
    minutesPerWeek: 240,
    lines: [
      [
        "them",
        "The weekly cash report is built. Runway is 19 months, burn down 3%.",
      ],
      ["me", "send it to the founders"],
      ["them", "Sent, with the two changes since last week on top."],
    ],
  },
  creative_revisions: {
    time: "10:15",
    title: "Client notes, sorted",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "2 clients replied on the deck. One loves it, one wants the type bigger.",
      ],
      ["me", "send the type note to the studio"],
      ["them", "Sent. They'll have a new proof tomorrow."],
    ],
  },
  creative_deadlines: {
    time: "17:00",
    title: "Deadlines, ahead of time",
    minutesPerWeek: 120,
    lines: [
      [
        "them",
        "The brand film is due Friday. At this pace you need 2 more days, so I blocked Thursday.",
      ],
      ["me", "good call"],
    ],
  },
  student_assignments: {
    time: "15:30",
    title: "Assignments, planned",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "3 assignments are due next week. I split them into 30-minute blocks on your calendar.",
      ],
      ["me", "move the essay one earlier"],
      ["them", "Moved to Monday."],
    ],
  },
  student_exams: {
    time: "19:00",
    title: "Exam prep",
    minutesPerWeek: 180,
    lines: [
      [
        "them",
        "Your stats exam is in 9 days. I made a study plan from the syllabus and booked a library room.",
      ],
      ["me", "quiz me tonight"],
      ["them", "Set for 8pm, 20 questions on chapters 3 to 5."],
    ],
  },
} as const satisfies Record<OnboardingNeed, DayMoment>;

/** Every GAIA day opens with the briefing, picked or not. */
export const DAY_OPENER: OnboardingNeed = "mornings";

/** Working weeks a year, for the yearly figure. */
export const WORKING_WEEKS_PER_YEAR = 48;

/** Hours in a working week, to say the yearly figure in weeks. */
export const HOURS_PER_WORK_WEEK = 40;
