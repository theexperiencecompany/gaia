import { notFound } from "next/navigation";
import { MORNING_ITEMS } from "./fixtures";
import { VariantDigest } from "./VariantDigest";
import { VariantFocus } from "./VariantFocus";
import { VariantTriage } from "./VariantTriage";

const VARIANTS = {
  digest: {
    name: "Digest",
    blurb: "Every open item in one scroll, each with its own dismiss.",
    render: () => <VariantDigest items={MORNING_ITEMS} />,
  },
  focus: {
    name: "Focus",
    blurb: "One item at a time with progress; skip or dismiss moves on.",
    render: () => <VariantFocus items={MORNING_ITEMS} />,
  },
  triage: {
    name: "Triage",
    blurb: "A compact list of rows; a tap opens the full card.",
    render: () => <VariantTriage items={MORNING_ITEMS} />,
  },
} as const;

type VariantKey = keyof typeof VARIANTS;

function isVariantKey(value: string): value is VariantKey {
  return Object.hasOwn(VARIANTS, value);
}

interface ActionPageDevProps {
  searchParams: Promise<{ variant?: string }>;
}

/** Dev gallery for the message action page (8a). Sample data only; Send and Approve call the real API and fail here. */
export default async function ActionPageDev({
  searchParams,
}: ActionPageDevProps) {
  const { variant } = await searchParams;

  if (variant !== undefined) {
    if (!isVariantKey(variant)) notFound();
    return (
      <div className="h-dvh overflow-y-auto bg-zinc-950">
        {VARIANTS[variant].render()}
      </div>
    );
  }

  return (
    <div className="min-h-dvh bg-zinc-950 px-6 py-10">
      <p className="mb-8 text-center font-mono text-xs text-zinc-500">
        /dev/action-page: dev fixture, sample data. Send and Approve call the
        real API and will fail here. Open one variant alone with
        ?variant=digest, focus or triage.
      </p>
      <div className="flex flex-wrap justify-center gap-10">
        {Object.entries(VARIANTS).map(([key, entry]) => (
          <section key={key} className="w-[390px]">
            <h2 className="text-sm font-medium text-zinc-200">{entry.name}</h2>
            <p className="mb-3 text-xs text-zinc-500">{entry.blurb}</p>
            <div className="h-[780px] overflow-y-auto rounded-[2rem] bg-black">
              {entry.render()}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
