import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { PageGaia } from "@/components/shared/PageGaia";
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
      <PageGaia pose="laurel" isLeft />
      <h1 className="title-page mb-4">{fillCurrentYear(config.heading)}</h1>
      <p className="text-xl leading-relaxed text-ink-muted">
        {config.subheading}
      </p>
    </header>
  );
}
