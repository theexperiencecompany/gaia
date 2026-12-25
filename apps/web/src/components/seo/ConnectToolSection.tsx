import { surfaceVariants } from "@shared/cards/surface";
import { getTranslations } from "next-intl/server";
import { BrandIcon } from "@/components/seo/BrandIcon";
import { SiteLink } from "@/components/seo/SiteLink";

interface ConnectToolSectionProps {
  readonly name: string;
  readonly slug: string;
  readonly marketplacePath: string;
}

/** The box on a rival's page that sends its users to connect that tool to GAIA. */
export async function ConnectToolSection({
  name,
  slug,
  marketplacePath,
}: ConnectToolSectionProps) {
  const t = await getTranslations("common");
  return (
    <section className={surfaceVariants({ size: "lg", className: "mb-16" })}>
      <h2 className="mb-3 flex items-center gap-2.5 text-2xl font-semibold text-ink-strong">
        <BrandIcon name={name} slug={slug} size={22} decorative />
        <span>{t("connect_tool_heading", { name })}</span>
      </h2>
      <p className="mb-6 leading-relaxed text-ink-muted">
        {t("connect_tool_desc", { name })}
      </p>
      <SiteLink
        href={marketplacePath}
        className="inline-flex items-center rounded-full bg-accent px-6 py-3 text-sm font-medium text-on-bright transition-opacity hover:opacity-90"
      >
        {t("connect_tool", { name })}
      </SiteLink>
    </section>
  );
}
