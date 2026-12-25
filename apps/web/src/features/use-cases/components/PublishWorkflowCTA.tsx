import { Add01Icon } from "@icons";
import Image from "next/image";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import UnifiedWorkflowCard from "@/features/workflows/components/shared/UnifiedWorkflowCard";
import { cn } from "@/lib/utils";
import type { SelectedWorkflowData } from "@/stores/composerStore.types";

const step = (category: string) => ({
  id: category,
  title: category,
  description: "",
  category,
});

/** Three that people really published, and where each lies in the pile. */
const PUBLISHED: readonly (SelectedWorkflowData & { place: string })[] = [
  {
    id: "hackernews-frontpage",
    title: "HackerNews Frontpage",
    description: "Daily newsletter to stay up to date with tech",
    steps: [step("hackernews")],
    place:
      "top-0 left-0 -rotate-6 group-hover:-translate-x-2 group-hover:-rotate-8 lg:top-5 lg:left-[1%]",
  },
  {
    id: "engineering-jobs",
    title: "Scrape new engineering job postings",
    description: "A daily search of job boards, in one list",
    steps: [step("search"), step("notion")],
    place:
      "top-3 left-[46%] rotate-5 group-hover:translate-x-2 group-hover:rotate-7 lg:-top-4 lg:left-[47%]",
  },
  {
    id: "posthog-metrics",
    title: "Daily PostHog Metrics Report",
    description: "Fetch metrics and then proceed",
    steps: [step("posthog")],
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
    <section className="group mx-auto mt-28 w-[calc(100%-2rem)] max-w-7xl overflow-hidden rounded-[2.75rem] bg-panel lg:grid lg:h-110 lg:grid-cols-[0.8fr_1fr]">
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
        {PUBLISHED.map(({ place, ...workflow }) => (
          <div key={workflow.id} className={cn(CARD, place)}>
            <UnifiedWorkflowCard selectedWorkflow={workflow} />
          </div>
        ))}
        <YourCard />
      </div>
    </section>
  );
}
