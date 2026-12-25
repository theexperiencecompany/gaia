import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { fillCurrentYear } from "@/lib/feature-data";
import type { BestHubConfig } from "./bestAssistantHubConfig";

export interface BestHubConfigProps {
  readonly config: BestHubConfig;
}

export function BestHubBreadcrumb({ config }: BestHubConfigProps) {
  return (
    <PageBreadcrumbs
      className="mb-8"
      items={[{ label: "Home", href: "/" }, { label: config.breadcrumbName }]}
    />
  );
}

export function BestHubHeader({ config }: BestHubConfigProps) {
  return (
    <header className="mb-12">
      <h1 className="mb-4 font-serif text-5xl font-normal text-ink-strong md:text-6xl">
        {fillCurrentYear(config.heading)}
      </h1>
      <p className="text-xl leading-relaxed text-ink-muted">
        {config.subheading}
      </p>
    </header>
  );
}
