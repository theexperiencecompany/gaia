import {
  CalendarIcon,
  CheckmarkBadge01Icon,
  CheckmarkBadge02Icon,
  Flag02Icon,
  ZapIcon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { FOUNDER_EMAIL } from "./demoConstants";
import EmailComposeCard from "./EmailComposeCardLoader";
import type { FinalCardType } from "./types";

// ─── Workflow card (developer use case) ───────────────────────────────────────
function WorkflowCard() {
  const steps = [
    { icon: "github", label: "GitHub PRs fetched", count: "4 open" },
    { icon: "linear", label: "Linear tickets synced", count: "12 in-progress" },
    { icon: "slack", label: "Posted to Slack", count: "#engineering-standup" },
  ];
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "w-full max-w-sm",
      })}
    >
      <div className="mb-3 flex items-center gap-2">
        <ZapIcon width={16} height={16} className="text-accent" />
        <span className="text-sm font-medium text-ink">
          Workflow: Daily Standup
        </span>
        <span className="ml-auto rounded-full bg-success-soft px-2 py-0.5 text-3xs text-success">
          Completed
        </span>
      </div>
      <div className="space-y-2">
        {steps.map((s) => (
          <div key={s.label} className="flex items-center gap-3">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center">
              {getToolCategoryIcon(s.icon, {
                width: 20,
                height: 20,
                showBackground: true,
              })}
            </div>
            <div className="flex min-w-0 flex-1 items-center justify-between">
              <span className="text-xs text-ink-body">{s.label}</span>
              <span className="text-3xs text-ink-faint">{s.count}</span>
            </div>
            <CheckmarkBadge01Icon
              width={14}
              height={14}
              className="text-success"
            />
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── Social content card (marketer use case) ──────────────────────────────────
// Shows scheduled draft posts ready to go out
function SocialContentCard() {
  const posts = [
    {
      platform: "twitter",
      platformColor: "#1d9bf0",
      initialColor: "text-on-bright",
      handle: "@gaiaapp",
      name: "GAIA App",
      verified: true,
      scheduledFor: "Mon · 9:00 AM",
      charCount: 104,
      charLimit: 280,
      hashtags: ["#AI", "#Productivity"],
      text: "We analyzed 6 months of top posts: threads with data get 3× more engagement. Here's the breakdown 🧵",
    },
    {
      platform: "linkedin",
      platformColor: "#0a66c2",
      initialColor: "text-on-dark",
      handle: "gaia-app",
      name: "GAIA App",
      verified: false,
      scheduledFor: "Wed · 11:00 AM",
      charCount: 98,
      charLimit: 3000,
      hashtags: ["#AI", "#FutureOfWork", "#Automation"],
      text: "AI assistants that actually do the work: 40% of tasks now completed autonomously. Here's what changed.",
    },
  ];

  return (
    <div className="flex w-full max-w-sm flex-col gap-2">
      <p className="px-1 text-2xs text-ink-faint">
        2 drafts scheduled · Mon to Wed
      </p>
      {posts.map((p) => (
        <div
          key={p.platform}
          className={surfaceVariants({
            tone: "panel",
            className: "flex w-full flex-col gap-2.5 border border-line-strong",
          })}
        >
          {/* Author row */}
          <div className="flex items-center gap-2.5">
            <div
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-2xs font-bold bg-picked ${p.initialColor}`}
              style={{ "--picked": p.platformColor }}
            >
              G
            </div>
            <div className="flex min-w-0 flex-1 flex-col">
              <div className="flex items-center gap-1">
                <span className="text-sm font-semibold text-ink">{p.name}</span>
                {p.verified && (
                  <CheckmarkBadge02Icon className="h-3.5 w-3.5 shrink-0 text-x-blue" />
                )}
              </div>
              <div className="flex items-center gap-1.5">
                <span className="text-2xs text-ink-faint">@{p.handle}</span>
                <span className="text-ink-faint">·</span>
                {getToolCategoryIcon(p.platform, { width: 11, height: 11 })}
              </div>
            </div>
            <span className="shrink-0 rounded-full bg-warning-soft px-2 py-0.5 text-3xs text-warning">
              {p.scheduledFor}
            </span>
          </div>

          {/* Post text */}
          <p className="text-xs leading-relaxed text-ink-body">{p.text}</p>

          {/* Hashtags */}
          <div className="flex flex-wrap gap-1">
            {p.hashtags.map((tag) => (
              <span key={tag} className="text-2xs text-x-blue">
                {tag}
              </span>
            ))}
          </div>

          {/* Footer: char count + draft badge */}
          <div className="flex items-center justify-between border-t border-line pt-2">
            <span className="text-2xs text-ink-faint">
              {p.charCount} / {p.charLimit} chars
            </span>
            <span className="rounded-full bg-tint px-2 py-0.5 text-3xs text-ink-muted">
              Draft · Ready to publish
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

// ─── Study tasks card (student use case) ─────────────────────────────────────
// Matches real TodoSection styling exactly
function StudyTasksCard() {
  const tasks = [
    {
      label: "Review Chapter 7: Data Structures",
      due: "Mon",
      priority: "high" as const,
    },
    {
      label: "Practice exam: Algorithms",
      due: "Tue",
      priority: "high" as const,
    },
    {
      label: "Read lecture notes: OS scheduling",
      due: "Wed",
      priority: "medium" as const,
    },
    { label: "Mock exam: Full paper", due: "Thu", priority: "medium" as const },
    { label: "Revision & weak areas", due: "Fri", priority: "low" as const },
  ];

  const priorityStyle = {
    high: { bg: "bg-danger-soft", text: "text-danger" },
    medium: { bg: "bg-warning-soft", text: "text-warning" },
    low: { bg: "bg-tag-blue-soft", text: "text-tag-blue" },
  };

  return (
    <div
      className={surfaceVariants({
        className: "w-fit min-w-105 rounded-bl-none",
      })}
    >
      <div className="mb-3 flex items-center justify-between">
        <span className="text-sm text-ink">Finals Study Plan</span>
        <span className="text-xs text-ink-faint">5 tasks · Added to Todos</span>
      </div>
      <div className="space-y-2">
        {tasks.map((t) => (
          <div
            key={t.label}
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "cursor-pointer transition-colors hover:bg-tint",
            })}
          >
            <div className="flex items-start gap-3">
              {/* Circular checkbox matching TodoSection */}
              <div className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-2 border-line-strong" />
              <div className="flex-1">
                <p className="text-sm font-medium text-ink">{t.label}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <span
                    className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${priorityStyle[t.priority].bg} ${priorityStyle[t.priority].text}`}
                  >
                    <Flag02Icon className="h-3 w-3" />
                    {t.priority}
                  </span>
                  <span className="flex items-center gap-1 rounded-full bg-tint px-2 py-0.5 text-xs text-ink-muted">
                    <CalendarIcon className="h-3 w-3" />
                    {t.due}
                  </span>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── Morning briefing card (executive use case) ───────────────────────────────
// Calendar events styled like the chat calendar cards + email list
function MorningBriefingCard() {
  const calendarEvents = [
    {
      title: "Product standup",
      time: "9:30 AM",
      color: "#00bbff",
      calendar: "Work",
    },
    {
      title: "1:1 with Engineering Lead",
      time: "11:00 AM",
      color: "#a855f7",
      calendar: "Work",
    },
    {
      title: "Board call: Q4 review",
      time: "3:00 PM",
      color: "#f97316",
      calendar: "Work",
    },
    {
      title: "Investor sync: Sequoia",
      time: "5:00 PM",
      color: "#22c55e",
      calendar: "Personal",
    },
  ];

  const emails = [
    { from: "Alex Chen", subject: "Re: Series A term sheet, action needed" },
    { from: "Sarah (Sequoia)", subject: "Prep materials for today's call" },
    { from: "Board <board@>", subject: "Q4 metrics deck: please review" },
  ];

  return (
    <div className="flex w-full max-w-sm flex-col gap-2">
      {/* Calendar section — matches chat calendar card styling */}
      <div className={surfaceVariants({ className: "w-full text-ink-strong" })}>
        <div className="mb-2 flex items-center justify-between">
          <span className="text-xs font-medium text-ink-muted">
            Today's meetings
          </span>
          <span className="text-3xs text-ink-faint">4 events</span>
        </div>
        <div className="space-y-1.5">
          {calendarEvents.map((ev) => (
            <div
              key={ev.title}
              className="relative flex items-start gap-2 rounded-lg p-3 pl-5 transition-colors hover:bg-tint bg-picked-soft"
              style={{ "--picked": ev.color }}
            >
              <div className="absolute left-1 top-0 flex h-full items-center">
                <div
                  className="h-[80%] w-1 flex-shrink-0 rounded-full bg-picked"
                  style={{ "--picked": ev.color }}
                />
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-sm leading-tight text-ink-strong">
                  {ev.title}
                </div>
                <div className="mt-0.5 flex items-center gap-2 text-xs text-ink-muted">
                  <span>{ev.time}</span>
                  <span className="text-ink-faint">·</span>
                  <span>{ev.calendar}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Urgent emails — matches EmailListCard item styling */}
      <div className="w-full overflow-hidden rounded-2xl bg-card">
        <div className="flex items-center justify-between px-4 py-2.5">
          <span className="text-xs font-medium text-ink-muted">
            Urgent emails
          </span>
          <span className="rounded-full bg-danger-soft px-2 py-0.5 text-3xs text-danger">
            3 unread
          </span>
        </div>
        <div className="divide-y divide-line-strong">
          {emails.map((em) => (
            <div
              key={em.subject}
              className="flex cursor-pointer items-start gap-3 px-4 py-3 transition-colors hover:bg-tint"
            >
              <div className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
              <div className="min-w-0 flex-1">
                <p className="text-xs font-medium text-ink">{em.from}</p>
                <p className="mt-0.5 truncate text-2xs text-ink-faint">
                  {em.subject}
                </p>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// ─── Router ────────────────────────────────────────────────────────────────────
export function DemoFinalCard({ type }: Readonly<{ type: FinalCardType }>) {
  switch (type) {
    case "email":
      return <EmailComposeCard emailData={FOUNDER_EMAIL} />;
    case "workflow":
      return <WorkflowCard />;
    case "tools":
      return <SocialContentCard />;
    case "tasks":
      return <StudyTasksCard />;
    case "briefing":
      return <MorningBriefingCard />;
    default:
      return null;
  }
}
