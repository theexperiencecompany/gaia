import { Add01Icon } from "@icons";
import type { TaskTemplateResponse } from "@shared/api/generated";
import Image from "next/image";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import TemplateCard from "@/features/use-cases/components/TemplateCard";
import { cn } from "@/lib/utils";

/** What a template says beyond its card, the same for every one in the pile. */
const UNSEEN = {
  author: null,
  body: "",
  categories: [],
  delivery: "now",
  icon: null,
  icon_color: null,
  is_featured: false,
  published_at: "",
  trigger: null,
} satisfies Partial<TaskTemplateResponse>;

/** Three that people really published, and where each lies in the pile. */
const PUBLISHED: readonly {
  id: string;
  title: string;
  summary: string;
  apps: string[];
  place: string;
}[] = [
  {
    id: "hackernews-frontpage",
    title: "HackerNews Frontpage",
    summary: "Daily newsletter to stay up to date with tech",
    apps: ["hackernews"],
    place:
      "top-0 left-0 -rotate-6 group-hover:-translate-x-2 group-hover:-rotate-8 lg:top-5 lg:left-[1%]",
  },
  {
    id: "engineering-jobs",
    title: "Scrape new engineering job postings",
    summary: "A daily search of job boards, in one list",
    apps: ["search", "notion"],
    place:
      "top-3 left-[46%] rotate-5 group-hover:translate-x-2 group-hover:rotate-7 lg:-top-4 lg:left-[47%]",
  },
  {
    id: "posthog-metrics",
    title: "Daily PostHog Metrics Report",
    summary: "Fetch metrics and then proceed",
    apps: ["posthog"],
    place:
      "top-44 left-[50%] -rotate-4 group-hover:translate-x-2 group-hover:-rotate-5 lg:top-54 lg:left-[51%]",
  },
];
const CARD =
  "absolute w-64 rounded-3xl shadow-object transition-[translate,rotate] duration-500 ease-out motion-reduce:transition-none sm:w-72";

/** The one that is still missing: the reader's own, on top of everyone's. */
function YourCard() {
  return (
    <div
      className={cn(
        CARD,
        "top-32 left-[4%] flex min-h-46 rotate-3 flex-col gap-2 bg-panel p-4 outline-2 outline-accent group-hover:-translate-y-2 group-hover:rotate-0 lg:top-42 lg:left-[19%]",
      )}
    >
      <span className="flex size-8 items-center justify-center rounded-lg bg-accent-soft text-accent">
        <Add01Icon className="size-5" />
      </span>
      <p className="text-lg font-medium">Your idea</p>
      <p className="text-xs text-ink-faint">
        The thing you never want to do twice
      </p>
      <div className="mt-auto flex items-center justify-between">
        <span className="flex items-center gap-2 text-sm text-ink-muted">
          <Image
            src="/images/landing/gaia-qr.webp"
            alt=""
            width={54}
            height={54}
            className="size-6.5"
          />
          You
        </span>
        <GaiaButton size="sm" className="font-medium">
          Publish
        </GaiaButton>
      </div>
    </div>
  );
}

export default function PublishWorkflowCTA() {
  const docsBaseUrl =
    process.env.NODE_ENV === "development"
      ? "http://localhost:3001"
      : "https://docs.heygaia.io";

  return (
    <section className="group mx-auto mt-28 w-[calc(100%-2rem)] max-w-7xl overflow-hidden rounded-5xl bg-panel lg:grid lg:h-110 lg:grid-cols-[0.8fr_1fr]">
      <div className="flex flex-col items-start justify-center px-8 pt-12 pb-10 sm:px-14 lg:py-0 lg:pl-16">
        <h2 className="title-section">Publish your own workflow</h2>
        <p className="mt-5 max-w-sm text-lg text-ink-muted">
          Build and share your automation ideas with the GAIA community
        </p>
        <LinkButton
          href={`${docsBaseUrl}/guides/marketplace`}
          target="_blank"
          rel="noopener noreferrer"
          className="mt-8"
        >
          Learn How
        </LinkButton>
      </div>
      {/* A picture made of the real cards: nothing in it can be pressed. */}
      <div
        inert
        aria-hidden
        className="relative mx-6 h-90 sm:mx-14 lg:mx-0 lg:h-auto"
      >
        {PUBLISHED.map(({ id, title, summary, apps, place }) => (
          <div key={id} className={cn(CARD, place)}>
            <TemplateCard
              template={{
                ...UNSEEN,
                id,
                slug: id,
                title,
                summary,
                apps: apps.map((app) => ({ id: app, name: app })),
              }}
            />
          </div>
        ))}
        <YourCard />
      </div>
    </section>
  );
}
