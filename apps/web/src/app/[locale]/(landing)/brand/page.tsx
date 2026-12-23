import "../../../styles/marketing.css";
import type { Metadata } from "next";
import Link from "next/link";

import JsonLd from "@/components/seo/JsonLd";
import {
  BRAND_DONTS,
  BRAND_INTRO,
  BRAND_LEGAL_NOTICE,
  BRAND_USAGE_GUIDELINES,
} from "@/features/landing/data/brandContent";
import { generatePageMetadata, organizationRef, siteConfig } from "@/lib/seo";

import { BrandAssets } from "./components/BrandAssets";
import { BrandColors } from "./components/BrandColors";
import { BrandGuidelines } from "./components/BrandGuidelines";
import { DownloadAll } from "./components/DownloadAll";

export const metadata: Metadata = generatePageMetadata({
  title: "GAIA Logo and Brand Assets: Download PNG and SVG",
  description:
    "Download the official GAIA logo, wordmark, and press kit in PNG and SVG, with the brand guidelines for using them in press, media, and partner materials.",
  path: "/brand",
  markdown: true,
  keywords: [
    "brand guidelines",
    "press kit",
    "brand assets",
    "logo download",
    "media kit",
    "brand resources",
    "company logos",
    "wordmark",
    "the experience company",
    "the experience company brand",
    "gaia branding",
    "gaia brand assets",
    "press materials",
    "marketing assets",
    "brand identity",
    "logo guidelines",
    "design assets",
    "brand manual",
    "visual identity",
  ],
  image: "/og-image.webp",
});

const COMPANY_ID = `${siteConfig.url}/#the-experience-company`;

const BRAND_SCHEMA = {
  "@context": "https://schema.org" as const,
  "@type": "WebPage" as const,
  name: "Brand Guidelines & Press Kit",
  description:
    "Official brand assets and press kit for The Experience Company and GAIA",
  url: `${siteConfig.url}/brand`,
  about: [
    {
      "@type": "Organization" as const,
      "@id": COMPANY_ID,
      name: "The Experience Company",
      url: siteConfig.url,
    },
    organizationRef,
  ],
};

export default function BrandPage() {
  return (
    <>
      <JsonLd data={BRAND_SCHEMA} />
      <div className="flex min-h-screen w-full justify-center py-28">
        <div className="w-full max-w-(--breakpoint-lg) space-y-16 px-4 sm:px-6 lg:px-8">
          <section>
            <div className="mx-auto max-w-3xl text-center">
              <h1 className="mb-6 text-4xl font-medium tracking-tight md:text-5xl">
                GAIA Logo and Brand Assets
              </h1>
              <p className="mb-4 text-lg text-ink-body dark:text-ink-faint">
                {BRAND_INTRO.lead}
              </p>
              <p className="mb-8 text-sm text-ink-muted">{BRAND_INTRO.note}</p>
              <DownloadAll />
            </div>
          </section>

          <section>
            <BrandGuidelines />
          </section>

          <section>
            <BrandAssets />
          </section>

          <section>
            <BrandColors />
          </section>

          <section>
            <div className="mx-auto max-w-3xl">
              <h2 className="mb-8 text-3xl font-medium">Usage Guidelines</h2>
              <div className="space-y-8">
                {BRAND_USAGE_GUIDELINES.map((group) => (
                  <div key={group.heading}>
                    <h3 className="mb-3 text-xl font-semibold">
                      {group.heading}
                    </h3>
                    <div className="space-y-3 text-ink-body dark:text-ink-faint">
                      {group.paragraphs.map((paragraph) => (
                        <p key={paragraph}>{paragraph}</p>
                      ))}
                    </div>
                  </div>
                ))}

                <div className="rounded-2xl bg-warning-50 p-4 dark:border-warning-900">
                  <h3 className="mb-2 text-lg font-semibold text-warning">
                    Don'ts
                  </h3>
                  <ul className="list-inside list-disc space-y-1 text-warning-800 dark:text-warning-300 text-sm">
                    {BRAND_DONTS.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </div>

                <div className="rounded-3xl bg-card p-4 dark:border-ink-muted">
                  <p className="mb-3">
                    <strong className="text-ink-body">Important:</strong>{" "}
                    {BRAND_LEGAL_NOTICE}
                  </p>
                  <p className="text-ink-body">
                    For questions or special requests, please{" "}
                    <Link
                      href="/contact"
                      className="text-accent hover:underline"
                    >
                      contact us
                    </Link>
                    .
                  </p>
                </div>
              </div>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
