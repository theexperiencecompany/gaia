import "../../../styles/marketing.css";
import type { Metadata } from "next";
import UseCasesPageClient from "@/app/[locale]/(landing)/use-cases/client";
import JsonLd from "@/components/seo/JsonLd";
import { templateIconElements } from "@/features/use-cases/icons/renderTemplateIcons";
import { TemplateIconElementsProvider } from "@/features/use-cases/icons/TemplateIconElements";
import {
  getCommunityTemplatesServer,
  getFeaturedTemplatesServer,
} from "@/features/use-cases/lib/serverTemplatesApi";
import { withoutTemplateCopies } from "@/features/use-cases/lib/templateCopies";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "AI Workflow Use Cases: Automate Email and Meetings",
  description:
    "Browse workflows that automate email, meetings, and scheduling with GAIA, including ones built by the community that you can run in your own account.",
  path: "/use-cases",
  card: { title: "Use cases you can hand over", pose: "list" },
  markdown: true,
  keywords: [
    "GAIA workflows",
    "AI automation workflows",
    "productivity workflows",
    "use cases",
    "automation examples",
    "community workflows",
    "AI task automation",
  ],
});

const COMMUNITY_LISTING_SIZE = 8;

export default async function UseCasesPage() {
  const [published, templates] = await Promise.all([
    getCommunityTemplatesServer(),
    getFeaturedTemplatesServer(),
  ]);
  // The official templates are listed above; a community copy of one would be the same card twice.
  // Filter the whole list before taking the newest few, so copies never crowd out originals.
  const community = withoutTemplateCopies(published, templates).slice(
    0,
    COMMUNITY_LISTING_SIZE,
  );

  const webPageSchema = generateWebPageSchema(
    "Use Cases & Workflows",
    "Explore powerful workflows and use cases for GAIA. Discover how others are using AI to automate tasks.",
    `${siteConfig.url}/use-cases`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
  ]);
  const itemListSchema = generateItemListSchema(
    community.map((template) => ({
      name: template.title,
      url: `${siteConfig.url}/use-cases/${template.slug}`,
    })),
  );

  return (
    <div className="relative h-fit min-h-screen pt-16 sm:pt-24">
      {/* No FAQPage schema here: this list page renders no visible FAQs,
          and FAQ rich results require the questions to be on the page. */}
      <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />

      <TemplateIconElementsProvider
        icons={templateIconElements([...templates, ...community])}
      >
        <UseCasesPageClient community={community} />
      </TemplateIconElementsProvider>
    </div>
  );
}
