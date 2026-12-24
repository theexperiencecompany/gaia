import type { ComboSectionProps } from "./ComboSections";

export function ComboHowItWorks({ data, t }: ComboSectionProps) {
  return (
    <section className="mb-16">
      <h2 className="mb-2 text-3xl font-semibold text-ink-strong">
        {t("automate.how_to_set_it_up")}
      </h2>
      <p className="mb-8 text-ink-muted">
        {t("automate.connect_in_steps", {
          toolA: data.toolA,
          toolB: data.toolB,
        })}
      </p>
      <ol className="space-y-6">
        {data.howItWorks.map((step, index) => (
          <li key={step.step} className="flex gap-5">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent-soft font-semibold text-accent">
              {index + 1}
            </div>
            <div>
              <h3 className="mb-1 text-lg font-semibold text-ink-strong">
                {step.step}
              </h3>
              <p className="leading-relaxed text-ink-muted">
                {step.description}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
