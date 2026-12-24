import { surfaceVariants } from "@shared/cards/surface";
import type { GuideData } from "@/features/guides/data/guidesData.types";

type GuideSteps = NonNullable<GuideData["steps"]>;
type GuideLimits = NonNullable<GuideData["limits"]>;

export function GuideStepList({ steps }: { readonly steps: GuideSteps }) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        {steps.heading}
      </h2>
      <ol className="space-y-4">
        {steps.items.map((step, index) => (
          <li key={step.name} className={surfaceVariants()}>
            <h3 className="mb-2 text-lg font-semibold text-ink-strong">
              {index + 1}. {step.name}
            </h3>
            <p className="leading-relaxed text-ink-muted">{step.text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function GuideLimitList({ limits }: { readonly limits: GuideLimits }) {
  return (
    <section className={surfaceVariants({ size: "lg", className: "mb-16" })}>
      <h2 className="mb-4 text-2xl font-semibold text-ink-strong">
        {limits.heading}
      </h2>
      <ul className="list-disc space-y-2 pl-6 text-lg leading-relaxed text-ink-body">
        {limits.items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}
