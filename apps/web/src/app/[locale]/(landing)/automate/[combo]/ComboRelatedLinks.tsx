import { surfaceVariants } from "@shared/cards/surface";
import { LinkButton } from "@/components/shared/LinkButton";
import type { ComboSectionProps } from "./ComboSections";

export function ComboMoreLink({ t }: Pick<ComboSectionProps, "t">) {
  return (
    <section className="mb-16">
      <div className={surfaceVariants({ size: "lg" })}>
        <h2 className="mb-3 text-2xl font-semibold text-ink-strong">
          {t("automate.explore_more_combos")}
        </h2>
        <p className="mb-6 leading-relaxed text-ink-muted">
          {t("automate.gaia_supports_combos")}
        </p>
        <LinkButton
          shape="pill"
          href="/marketplace"
          variant="primary"
          className=""
        >
          {t("common.browse_marketplace")}
        </LinkButton>
      </div>
    </section>
  );
}
