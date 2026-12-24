import "../../../../styles/marketing.css";
import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";

import UseCaseDetailClient from "@/app/[locale]/(landing)/use-cases/[slug]/client";
import JsonLd from "@/components/seo/JsonLd";
import { DEFAULT_TASK_ICON_COLOR } from "@/features/tasks/icons/taskIconStyle";
import {
  templateIconElement,
  templateIconElements,
} from "@/features/use-cases/icons/renderTemplateIcons";
import { TemplateIconElementsProvider } from "@/features/use-cases/icons/TemplateIconElements";
import { relatedUseCases } from "@/features/use-cases/lib/relatedUseCases";
import {
  getCommunityTemplatesServer,
  getFeaturedTemplatesServer,
  getTemplateServer,
} from "@/features/use-cases/lib/serverTemplatesApi";
import {
  findCopiedTemplate,
  withoutTemplateCopies,
} from "@/features/use-cases/lib/templateCopies";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import { generateBreadcrumbSchema, siteConfig } from "@/lib/seo";
import {
  generateUseCaseMetadata,
  generateUseCaseStructuredData,
} from "@/utils/seoUtils";

interface PageProps {
  params: Promise<{ readonly slug: string }>;
}

/** The hero tile draws the template's icon at this size. */
const HERO_ICON_SIZE = 26;

async function allStaticParams() {
  const [featured, community] = await Promise.all([
    getFeaturedTemplatesServer(),
    getCommunityTemplatesServer(),
  ]);
  return [...featured, ...community].map(({ slug }) => ({ slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = true;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { slug } = await params;
  const template = await getTemplateServer(slug);
  if (!template) return {};
  // One somebody republished points search engines at the original.
  const original = template.is_featured
    ? undefined
    : findCopiedTemplate(template, await getFeaturedTemplatesServer());
  return generateUseCaseMetadata(template, original?.slug);
}

export default async function UseCaseDetailPage({
  params,
}: Readonly<PageProps>) {
  const { slug } = await params;
  const template = await getTemplateServer(slug);
  if (!template) notFound();
  // An address made of its id, as old links are, moves to the one it is known by.
  if (template.slug !== slug) redirect(`/use-cases/${template.slug}`);

  const [featured, community] = await Promise.all([
    getFeaturedTemplatesServer(),
    getCommunityTemplatesServer(),
  ]);
  const related = relatedUseCases(template, [
    ...featured,
    ...withoutTemplateCopies(community, featured),
  ]);

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
    { name: template.title, url: `${siteConfig.url}/use-cases/${slug}` },
  ]);

  return (
    <>
      <JsonLd
        data={[generateUseCaseStructuredData(template), breadcrumbSchema]}
      />
      <TemplateIconElementsProvider icons={templateIconElements(related)}>
        <UseCaseDetailClient
          template={template}
          relatedUseCases={related}
          heroIconElement={templateIconElement(
            template.icon,
            template.icon_color ?? DEFAULT_TASK_ICON_COLOR,
            HERO_ICON_SIZE,
          )}
        />
      </TemplateIconElementsProvider>
    </>
  );
}
