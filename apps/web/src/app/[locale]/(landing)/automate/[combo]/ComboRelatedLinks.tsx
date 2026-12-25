import { surfaceVariants } from "@shared/cards/surface";
import { LinkButton } from "@/components/shared/LinkButton";
import type { ComboSectionProps } from "./ComboSections";

export function ComboMoreLink({ t }: Pick<ComboSectionProps, "t">) {
  return (
    <section className="mb-16">
      <div
        className={surfaceVariants({ size: "lg", className: "rounded-[2rem]" })}
      >
        <h2 className="title-part mb-3">{t("automate.explore_more_combos")}</h2>
        <p className="mb-6 leading-relaxed text-ink-muted">
          {t("automate.gaia_supports_combos")}
        </p>
        <LinkButton href="/marketplace" variant="primary" className="">
          {t("common.browse_marketplace")}
        </LinkButton>
      </div>
    </section>
  );
}
