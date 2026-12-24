import { surfaceVariants } from "@shared/cards/surface";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import type { ComboSectionProps } from "./ComboSections";

export function ComboIntro({ data }: Pick<ComboSectionProps, "data">) {
  return (
    <section className="mb-16">
      <ProseParagraphs
        text={data.intro}
        className="text-lg leading-relaxed text-ink-body"
      />
    </section>
  );
}

export function ComboUseCases({ data, t }: ComboSectionProps) {
  return (
    <section className="mb-16">
      <h2 className="mb-2 text-3xl font-semibold text-ink-strong">
        {data.useCases.length} {t("automate.things_you_can_automate")}
      </h2>
      <p className="mb-8 text-ink-muted">
        {t("automate.everything_gaia_can_do", {
          toolA: data.toolA,
          toolB: data.toolB,
        })}
      </p>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {data.useCases.map((useCase, index) => (
          <div
            key={useCase.title}
            className={surfaceVariants({
              className: "transition-colors hover:bg-card-hover",
            })}
          >
            <div className="mb-3 flex items-start gap-3">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-sm font-semibold text-accent">
                {index + 1}
              </span>
              <h3 className="text-base font-semibold text-ink-strong">
                {useCase.title}
              </h3>
            </div>
            <p className="text-sm leading-relaxed text-ink-muted">
              {useCase.description}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}
