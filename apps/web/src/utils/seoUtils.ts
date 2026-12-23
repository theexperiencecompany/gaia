import type { TaskTemplateResponse } from "@shared/api/generated";
import type { Metadata } from "next";
import type { HowTo, WithContext } from "schema-dts";
import { type BlogContentPost, blogLastModified } from "@/lib/blog";
import {
  brandedTitle,
  generatePageMetadata,
  organizationRef,
  siteConfig,
} from "@/lib/seo";
import {
  generateUseCaseDescription,
  generateUseCaseTitle,
} from "@/utils/useCaseMeta";

/**
 * Generates metadata for a blog post
 */
export function generateBlogMetadata(blog: BlogContentPost): Metadata {
  return {
    ...generatePageMetadata({
      title: blog.metaTitle ?? blog.title,
      description: blog.description,
      path: `/blog/${blog.slug}`,
      image: blog.image || siteConfig.ogImage,
      type: "article",
      publishedTime: blog.date,
      modifiedTime: blogLastModified(blog),
      authors: blog.authors.map((author) => author.name),
      section: blog.category,
    }),
    authors: blog.authors.map((author) => ({ name: author.name })),
  };
}

/** Metadata for a use case page; a copy of another page passes that page's slug as canonical. */
export function generateUseCaseMetadata(
  template: TaskTemplateResponse,
  canonicalSlug: string = template.slug,
): Metadata {
  const description = generateUseCaseDescription(template);
  const canonicalUrl = `/use-cases/${canonicalSlug}`;
  const ogImageUrl = `/api/og/use-case?slug=${template.slug}`;

  const title = brandedTitle(generateUseCaseTitle(template));
  const keywords = [
    template.title,
    ...template.categories,
    ...template.apps.map((app) => app.name),
    "AI automation",
    "workflow automation",
    siteConfig.short_name,
  ].join(", ");

  return {
    // Absolute: brandedTitle has already decided whether " | GAIA" fits.
    title: { absolute: title },
    description,
    keywords,
    authors: [
      { name: template.author?.name ?? `${siteConfig.short_name} Team` },
    ],

    openGraph: {
      title,
      description,
      url: canonicalUrl,
      siteName: siteConfig.name,
      images: [
        {
          url: ogImageUrl,
          width: 1200,
          height: 630,
          alt: `${template.title} - GAIA Workflow`,
        },
      ],
      type: "article",
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [
        {
          url: ogImageUrl,
          width: 1200,
          height: 630,
          alt: `${template.title} - GAIA Workflow`,
        },
      ],
      site: "@trygaia",
      creator: "@trygaia",
    },
    alternates: { canonical: canonicalUrl },
    robots: { index: true, follow: true },
  };
}

/**
 * Generates JSON-LD structured data for a use case page
 */
export function generateUseCaseStructuredData(
  template: TaskTemplateResponse,
): WithContext<HowTo> {
  const ogImageUrl = `${siteConfig.url}/api/og/use-case?slug=${template.slug}`;
  const url = `${siteConfig.url}/use-cases/${template.slug}`;

  const structuredData: WithContext<HowTo> = {
    "@context": "https://schema.org",
    "@type": "HowTo",
    "@id": `${url}#howto`,
    name: template.title,
    description: template.summary,
    image: ogImageUrl,
    publisher: organizationRef,
    url,
    inLanguage: "en-US",
  };

  // GAIA's own templates are authored by the organization. A community author has
  // no public profile to identify them by, so they get the visible byline, not a Person.
  if (!template.author) structuredData.author = organizationRef;

  structuredData.step = [
    {
      "@type": "HowToStep",
      position: 1,
      name: template.title,
      text: template.body,
    },
  ];
  if (template.apps.length > 0)
    structuredData.tool = template.apps.map((app) => ({
      "@type": "HowToTool" as const,
      name: app.name,
    }));

  return structuredData;
}
