import { BOT_URLS } from "@shared/constants/bots";
import type { Metadata } from "next";
import type {
  AboutPage,
  Answer,
  Article,
  BreadcrumbList,
  ContactPage,
  DefinedTerm,
  FAQPage,
  HowTo,
  HowToStep,
  ItemList,
  ListItem,
  Offer,
  Organization,
  Person,
  Question,
  SoftwareApplication,
  WebPage,
  WebSite,
  WithContext,
} from "schema-dts";
import type { GaiaPose } from "@/config/gaiaPoses";
import SEO_SNIPPET from "@/config/seoSnippet.json";
import { SITE_URL } from "@/config/site";
import {
  ADVERTISED_PRO_MONTHLY,
  ADVERTISED_PRO_MONTHLY_PRICE,
} from "@/features/pricing/advertisedPrice";
import { localizePath } from "@/i18n/config";
import { markdownPath } from "@/lib/pageMarkdown/markdownPath";

const GLOSSARY_PATH = "/learn";

// Site-wide SEO Configuration
export const siteConfig = {
  short_name: "GAIA",
  name: "GAIA - Your Personal AI Assistant",
  /** Homepage title: leads with "GAIA AI" (the query that clicks) and says what GAIA does, since "gaia" alone names many things. */
  homeTitle: "GAIA AI: The Personal Assistant That Acts Before You Ask",
  fullName: "GAIA - Your Personal AI Assistant from The Experience Company",
  description:
    "GAIA is your source-available personal AI assistant that proactively manages your email, calendar, todos, workflows and digital tools to boost productivity.",
  url: SITE_URL,
  ogImage: "/og-image.webp",
  links: {
    twitter: "https://x.com/trygaia",
    github: "https://github.com/theexperiencecompany",
    repo: "https://github.com/theexperiencecompany/gaia",
    discord: BOT_URLS.discord,
    linkedin: "https://www.linkedin.com/company/heygaia",
    whatsapp: "https://whatsapp.heygaia.io",
    youtube: "https://www.youtube.com/@heygaia_io",
    instagram: "https://www.instagram.com/heygaia_io/",
    productHunt: "https://www.producthunt.com/products/heygaia",
  },
  founders: [
    {
      name: "Aryan Randeriya",
      role: "Founder & CEO",
      twitter: "https://twitter.com/aryanranderiya",
      linkedin: "https://www.linkedin.com/in/aryanranderiya/",
      github: "https://github.com/aryanranderiya",
    },
    {
      name: "Dhruv Maradiya",
      role: "Founder & CTO",
      twitter: "https://twitter.com/dhruvmaradiya",
      linkedin: "https://www.linkedin.com/in/dhruvmaradiya/",
      github: "https://github.com/dhruv-maradiya",
    },
  ],
} as const;

/** One node per entity: every page declares the Organization and WebSite in full once and refers to them by these ids. */
const ORGANIZATION_ID = `${SITE_URL}/#organization`;
const WEBSITE_ID = `${SITE_URL}/#website`;
const PRODUCT_ID = `${SITE_URL}/#product`;

/** The GAIA Organization by reference, for every publisher, author and mainEntity that names it. */
export const organizationRef = { "@id": ORGANIZATION_ID } as const;
const websiteRef = { "@id": WEBSITE_ID } as const;

export interface PersonProfile {
  readonly name: string;
  readonly jobTitle?: string;
  readonly url?: string;
  readonly sameAs?: readonly (string | undefined)[];
}

function personSlug(name: string): string {
  return name
    .toLowerCase()
    .replaceAll(/[^a-z0-9]+/g, "-")
    .replaceAll(/^-|-$/g, "");
}

/**
 * The canonical profile for a known person. Every page names the founders, so
 * the founder data is the single source: a blog byline cannot drift to a
 * different `url` or `sameAs` set than the Organization's founders array.
 */
function canonicalPersonProfile(profile: PersonProfile): PersonProfile {
  const slug = personSlug(profile.name);
  const founder = siteConfig.founders.find(
    (candidate) => personSlug(candidate.name) === slug,
  );
  if (founder) {
    return {
      name: founder.name,
      jobTitle: founder.role,
      url: founder.linkedin,
      sameAs: [founder.twitter, founder.linkedin, founder.github],
    };
  }
  return {
    name: profile.name,
    jobTitle: profile.jobTitle,
    url: profile.url,
    sameAs: profile.sameAs ?? [],
  };
}

/** A person with a stable site-level @id, so the same author on several pages is one entity. */
export function generatePersonSchema(profile: PersonProfile): Person {
  const { name, jobTitle, url, sameAs = [] } = canonicalPersonProfile(profile);
  const profiles = sameAs.filter((link): link is string => Boolean(link));
  return {
    "@type": "Person",
    "@id": `${SITE_URL}/#person-${personSlug(name)}`,
    name,
    ...(jobTitle && { jobTitle }),
    ...(url && { url }),
    ...(profiles.length > 0 && { sameAs: profiles }),
  };
}

function founderSchema(founder: (typeof siteConfig.founders)[number]): Person {
  return generatePersonSchema({
    name: founder.name,
    jobTitle: founder.role,
    url: founder.linkedin,
    sameAs: [founder.twitter, founder.linkedin, founder.github],
  });
}

// Common keywords for all pages
const commonKeywords = [
  "GAIA",
  "GAIA AI",
  "heygaia",
  "AI Assistant",
  "Personal AI",
  "Productivity",
  "Automation",
  "Task Management",
  "Virtual Assistant",
  "Smart Assistant",
  "AI Productivity Tool",
  "Digital Assistant",
];

/**
 * Generate canonical URL for a page
 */
function getCanonicalUrl(path: string): string {
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  // Return relative URL - metadataBase in layout will handle absolute URL
  return cleanPath;
}

/**
 * Generate comprehensive page metadata with SEO best practices
 */
export interface PageMetadataOptions {
  title: string;
  description?: string;
  path: string;
  keywords?: string[];
  image?: string;
  /** Draws the link preview from the page's own heading and GAIA pose, in place of `image`. */
  card?: { title: string; pose: GaiaPose };
  type?: "website" | "article" | "profile";
  publishedTime?: string;
  modifiedTime?: string;
  authors?: string[];
  noIndex?: boolean;
  section?: string;
  /** The page serves a markdown variant at `<path>.md`; advertised as a `text/markdown` alternate for agents. */
  markdown?: boolean;
}

/** Longest title a result snippet shows without truncating it. */
const TITLE_MAX_LENGTH = SEO_SNIPPET.titleLength.max;
/** Shortest title that still says what the page is about. */
const TITLE_MIN_LENGTH = SEO_SNIPPET.titleLength.min;
/** Longest meta description a result snippet shows without truncating it. */
const DESCRIPTION_MAX_LENGTH = SEO_SNIPPET.descriptionLength.max;
const BRAND_SUFFIX = ` | ${siteConfig.short_name}`;
const BRAND_PATTERN = new RegExp(`\\b${siteConfig.short_name}\\b`);

/** Whether the layout template's " | GAIA" applies: the brand is absent and the suffixed title still fits. */
function takesBrandSuffix(title: string): boolean {
  return (
    !BRAND_PATTERN.test(title) &&
    title.length + BRAND_SUFFIX.length <= TITLE_MAX_LENGTH
  );
}

/** The title as the result snippet shows it: suffixed with " | GAIA" when that still fits. */
export function brandedTitle(title: string): string {
  return takesBrandSuffix(title) ? `${title}${BRAND_SUFFIX}` : title;
}

function trimAtWord(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max + 1);
  return cut.slice(0, cut.lastIndexOf(" ")).trimEnd();
}

/** The most descriptive candidate that still takes the brand suffix and is not too short to describe the page, else the first that fits bare. */
export function fitTitle(candidates: readonly string[]): string {
  const branded =
    candidates.find(
      (title) =>
        takesBrandSuffix(title) &&
        brandedTitle(title).length >= TITLE_MIN_LENGTH,
    ) ?? candidates.find(takesBrandSuffix);
  if (branded) return branded;
  const bare = candidates.find((title) => title.length <= TITLE_MAX_LENGTH);
  return bare ?? trimAtWord(candidates.at(-1) ?? "", TITLE_MAX_LENGTH);
}

function asSentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?]["')]?$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** Join sentences in priority order, skipping any that would run the description past the snippet. */
export function fitDescription(sentences: readonly string[]): string {
  const [lead = "", ...rest] = sentences
    .filter((sentence) => sentence.trim() !== "")
    .map(asSentence);
  let description = lead;
  if (description.length > DESCRIPTION_MAX_LENGTH) {
    return `${trimAtWord(description, DESCRIPTION_MAX_LENGTH - 1)}…`;
  }
  for (const sentence of rest) {
    const next = `${description} ${sentence}`;
    if (next.length <= DESCRIPTION_MAX_LENGTH) description = next;
  }
  return description;
}

export function generatePageMetadata({
  title,
  description = siteConfig.description,
  path,
  keywords = [],
  card,
  image = card
    ? `/api/og/page?${new URLSearchParams(card)}`
    : siteConfig.ogImage,
  type = "website",
  publishedTime,
  modifiedTime,
  authors,
  noIndex = false,
  section,
  markdown = false,
}: PageMetadataOptions): Metadata {
  const url = getCanonicalUrl(path);

  // The template appends " | GAIA" only where the brand is absent and the
  // suffix still fits the result snippet; otherwise the title renders as-is.
  const isHomepage = path === "/" || title === siteConfig.name;
  let pageTitle: Metadata["title"] = { absolute: title };
  if (isHomepage) pageTitle = { absolute: siteConfig.homeTitle };
  else if (takesBrandSuffix(title)) pageTitle = title;

  // Full title for OpenGraph, suffixed by the same rule
  const fullTitle = isHomepage ? siteConfig.fullName : brandedTitle(title);

  const allKeywords = [...commonKeywords, ...keywords];

  // Image URL: Return relative path or absolute URL
  // Next.js metadataBase will resolve relative URLs automatically
  const imageUrl = /^(http|\/)/.test(image) ? image : `/${image}`;

  const metadata: Metadata = {
    title: pageTitle,
    description,
    keywords: allKeywords,
    alternates: {
      canonical: url,
      ...(markdown && { types: { "text/markdown": markdownPath(path) } }),
    },
    openGraph: {
      title: fullTitle,
      description,
      url,
      siteName: siteConfig.fullName,
      images: [
        {
          url: imageUrl,
          width: 1200,
          height: 630,
          alt: `${title} - ${siteConfig.short_name}`,
        },
      ],
      locale: "en_US",
      type,
    },
    twitter: {
      card: "summary_large_image",
      title: fullTitle,
      description,
      images: [
        {
          url: imageUrl,
          width: 1200,
          height: 630,
          alt: `${title} - ${siteConfig.short_name}`,
        },
      ],
      creator: "@trygaia",
      site: "@trygaia",
    },
  };

  // Add article-specific metadata
  if (type === "article") {
    metadata.openGraph = {
      ...metadata.openGraph,
      type: "article",
      publishedTime,
      modifiedTime,
      authors,
      section,
    };
  }

  // Add noindex for private pages
  if (noIndex) {
    metadata.robots = {
      index: false,
      follow: false,
    };
  }

  return metadata;
}

/**
 * Generate Organization structured data (JSON-LD)
 * Enhanced for GAIA brand disambiguation in Google Knowledge Graph
 */
export function generateOrganizationSchema(): WithContext<Organization> {
  return {
    "@context": "https://schema.org",
    "@type": "Organization",
    "@id": ORGANIZATION_ID,
    name: siteConfig.short_name,
    alternateName: [
      "GAIA AI",
      "GAIA AI Assistant",
      "Hey GAIA",
      "GAIA Assistant",
      "GAIA Personal AI",
      "heygaia",
    ],
    url: siteConfig.url,
    logo: `${siteConfig.url}/images/logos/logo.webp`,
    image: `${siteConfig.url}/og-image.webp`,
    description: siteConfig.description,
    foundingDate: "2025",
    foundingLocation: {
      "@type": "Place",
      name: "India",
    },
    founders: siteConfig.founders.map(founderSchema),
    // Profiles of this organization on other sites; its own domains and invite links are not sameAs.
    sameAs: [
      siteConfig.links.twitter,
      siteConfig.links.github,
      siteConfig.links.repo,
      siteConfig.links.linkedin,
      siteConfig.links.youtube,
      siteConfig.links.instagram,
      siteConfig.links.productHunt,
    ],
    contactPoint: {
      "@type": "ContactPoint",
      contactType: "Customer Support",
      url: `${siteConfig.url}/contact`,
      availableLanguage: ["English"],
    },
    slogan: "Your Personal AI Assistant",
    keywords: "AI assistant, personal AI, productivity, automation, GAIA",
  };
}

/**
 * Generate WebSite structured data (JSON-LD)
 */
export function generateWebSiteSchema(): WithContext<WebSite> {
  return {
    "@context": "https://schema.org",
    "@type": "WebSite",
    "@id": WEBSITE_ID,
    name: siteConfig.short_name,
    alternateName: ["GAIA AI", "heygaia"],
    url: siteConfig.url,
    description: siteConfig.description,
    publisher: organizationRef,
  };
}

/** When the content a page shows was published and last changed; the sitemap lastmod reads the same date. */
export interface ContentDates {
  readonly published?: string;
  readonly modified?: string;
}

/** WebPage JSON-LD; dates only when the content has them, never the render time. */
export function generateWebPageSchema(
  title: string,
  description: string,
  url: string,
  breadcrumbs?: Array<{ name: string; url: string }>,
  dates?: ContentDates,
): WithContext<WebPage> {
  const schema: WithContext<WebPage> = {
    "@context": "https://schema.org",
    "@type": "WebPage",
    name: title,
    description,
    url,
    author: organizationRef,
    ...(dates?.published && { datePublished: dates.published }),
    ...(dates?.modified && { dateModified: dates.modified }),
    isPartOf: websiteRef,
  };

  if (breadcrumbs && breadcrumbs.length > 0) {
    schema.breadcrumb = {
      "@type": "BreadcrumbList",
      itemListElement: breadcrumbs.map(
        (crumb, index): ListItem => ({
          "@type": "ListItem",
          position: index + 1,
          name: crumb.name,
          item: crumb.url.startsWith("http")
            ? crumb.url
            : `${siteConfig.url}${getCanonicalUrl(crumb.url)}`,
        }),
      ),
    };
  }

  return schema;
}

/**
 * Generate BreadcrumbList structured data (JSON-LD)
 */
export function generateBreadcrumbSchema(
  items: Array<{ name: string; url: string }>,
): WithContext<BreadcrumbList> {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: items.map(
      (item, index): ListItem => ({
        "@type": "ListItem",
        position: index + 1,
        name: item.name,
        item: item.url.startsWith("http")
          ? item.url
          : `${siteConfig.url}${getCanonicalUrl(item.url)}`,
      }),
    ),
  };
}

/**
 * Generate FAQ structured data (JSON-LD)
 */
export function generateFAQSchema(
  faqs: Array<{ question: string; answer: string }>,
): WithContext<FAQPage> {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: faqs.map(
      (faq): Question => ({
        "@type": "Question",
        name: faq.question,
        acceptedAnswer: {
          "@type": "Answer",
          text: faq.answer,
        } as Answer,
      }),
    ),
  };
}

/** The one paid plan of hosted GAIA, billed monthly at the advertised price. */
export function generateProOffer(): Offer {
  const price = String(ADVERTISED_PRO_MONTHLY_PRICE);
  return {
    "@type": "Offer",
    name: "GAIA Pro",
    description:
      "Hosted GAIA, billed monthly. Self-hosting is free for non-commercial use.",
    price,
    priceCurrency: ADVERTISED_PRO_MONTHLY.currency,
    priceSpecification: {
      "@type": "UnitPriceSpecification",
      price,
      priceCurrency: ADVERTISED_PRO_MONTHLY.currency,
      unitCode: "MON",
    },
    availability: "https://schema.org/InStock",
    url: `${siteConfig.url}/pricing`,
  };
}

/**
 * Generate Product/SoftwareApplication structured data (JSON-LD)
 */
export function generateProductSchema(): WithContext<SoftwareApplication> {
  return {
    "@context": "https://schema.org",
    "@type": "SoftwareApplication",
    "@id": PRODUCT_ID,
    name: siteConfig.short_name,
    applicationCategory: "ProductivityApplication",
    applicationSubCategory: "AI Assistant",
    operatingSystem: "Web, Windows, macOS, Linux",
    description: siteConfig.description,
    url: siteConfig.url,
    image: `${siteConfig.url}/og-image.webp`,
    downloadUrl: `${siteConfig.url}/download`,
    featureList:
      "Email management, Calendar automation, Task management, AI workflows, Integrations, Open source, Self-hostable",
    sameAs: [siteConfig.links.repo],
    offers: generateProOffer(),
    author: organizationRef,
  };
}

/**
 * Generate Article/BlogPosting structured data (JSON-LD)
 */
export function generateArticleSchema({
  title,
  description,
  url,
  image,
  publishedDate,
  modifiedDate,
  authors,
  category,
}: Readonly<{
  title: string;
  description: string;
  url: string;
  image: string;
  publishedDate: string;
  modifiedDate: string;
  authors: readonly PersonProfile[];
  category?: string;
}>): WithContext<Article> {
  return {
    "@context": "https://schema.org",
    "@type": "BlogPosting",
    headline: title,
    description,
    image,
    url,
    datePublished: publishedDate,
    dateModified: modifiedDate,
    author: authors.map(generatePersonSchema),
    publisher: organizationRef,
    mainEntityOfPage: {
      "@type": "WebPage",
      "@id": url,
    } as WebPage,
    ...(category && { articleSection: category }),
  };
}

/**
 * Generate HowTo structured data for tutorials/workflows (JSON-LD)
 */
export function generateHowToSchema(
  name: string,
  description: string,
  steps: Array<{ name: string; text: string; image?: string }>,
): WithContext<HowTo> {
  return {
    "@context": "https://schema.org",
    "@type": "HowTo",
    name,
    description,
    step: steps.map(
      (step, index): HowToStep => ({
        "@type": "HowToStep",
        position: index + 1,
        name: step.name,
        text: step.text,
        ...(step.image && {
          image: step.image,
        }),
      }),
    ),
  };
}

/**
 * Generate ItemList structured data (JSON-LD) for a summary page.
 * Plain ListItems carrying url and name: a typed nested item (Product,
 * SoftwareApplication) makes Google validate it as that rich result and flag
 * the offers and reviews a list entry does not have.
 */
export function generateItemListSchema(
  items: ReadonlyArray<{ name: string; url: string }>,
): WithContext<ItemList> {
  return {
    "@context": "https://schema.org",
    "@type": "ItemList",
    itemListElement: items.map(
      (item, index): ListItem => ({
        "@type": "ListItem",
        position: index + 1,
        name: item.name,
        url: item.url,
      }),
    ),
  };
}

/**
 * Generate ContactPage structured data (JSON-LD)
 */
export function generateContactPageSchema(): WithContext<ContactPage> {
  return {
    "@context": "https://schema.org",
    "@type": "ContactPage",
    name: "Contact GAIA",
    description: "Get in touch with the GAIA team",
    url: `${siteConfig.url}/contact`,
    mainEntity: organizationRef,
  };
}

/**
 * Generate AboutPage structured data (JSON-LD)
 */
export function generateAboutPageSchema(): WithContext<AboutPage> {
  return {
    "@context": "https://schema.org",
    "@type": "AboutPage",
    name: "About GAIA",
    description: "Learn about GAIA's mission and the team behind it",
    url: `${siteConfig.url}/about`,
    mainEntity: organizationRef,
  };
}

/** A glossary term in one locale: each translation is its own entity, identified by its own page. */
export function generateDefinedTermSchema({
  term,
  definition,
  path,
  locale,
}: {
  readonly term: string;
  readonly definition: string;
  readonly path: string;
  readonly locale: string;
}): WithContext<DefinedTerm> {
  const url = `${SITE_URL}${localizePath(path, locale)}`;
  const glossaryUrl = `${SITE_URL}${localizePath(GLOSSARY_PATH, locale)}`;
  return {
    "@context": "https://schema.org",
    "@type": "DefinedTerm",
    "@id": `${url}#term`,
    name: term,
    description: definition,
    url,
    inDefinedTermSet: {
      "@type": "DefinedTermSet",
      "@id": `${glossaryUrl}#glossary`,
      name: "GAIA AI Glossary",
      url: glossaryUrl,
      inLanguage: locale,
    },
  };
}
