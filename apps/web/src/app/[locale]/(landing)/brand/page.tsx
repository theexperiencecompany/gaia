import type { Metadata } from "next";
import Link from "next/link";

import { EffectMarketingBrandBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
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

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface BrandPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function BrandPage({
  searchParams,
}: Readonly<BrandPageProps>) {
  const { effect } = await searchParams;

  return (
    <>
      <JsonLd data={BRAND_SCHEMA} />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingBrandBranch apiBaseUrl={API_BASE_URL} />
      ) : (
        <div className="flex min-h-screen w-full justify-center py-28">
          <div className="w-full max-w-(--breakpoint-lg) space-y-16 px-4 sm:px-6 lg:px-8">
            <section>
              <div className="mx-auto max-w-3xl text-center">
                <h1 className="mb-6 text-4xl font-medium tracking-tight md:text-5xl">
                  GAIA Logo and Brand Assets
                </h1>
                <p className="mb-4 text-lg text-foreground-600 dark:text-foreground-400">
                  Download the official GAIA logo as SVG or PNG, the GAIA
                  wordmark in black and white, and The Experience Company logos.
                  Use the SVG for print and anything that scales, and the PNG
                  for slides, documents and social posts.
                </p>
                <p className="mb-8 text-sm text-foreground-500">
                  These are the assets for GAIA, the proactive AI assistant at
                  heygaia.io, made by The Experience Company. GAIA is not
                  affiliated with the Gaia streaming service or other companies
                  that share the name.
                </p>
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
                  <div>
                    <h3 className="mb-3 text-xl font-semibold">Logo Usage</h3>
                    <div className="space-y-3 text-foreground-600 dark:text-foreground-400">
                      <p>
                        Use the full logo with wordmark whenever space allows.
                        For tight layouts or logo grids, the standalone icon is
                        acceptable.
                      </p>
                      <p>
                        Monochrome usage is preferred. Use white logos on dark
                        backgrounds and black logos on light backgrounds for
                        optimal visibility and brand consistency.
                      </p>
                    </div>
                  </div>

                  <div>
                    <h3 className="mb-3 text-xl font-semibold">
                      Spacing & Sizing
                    </h3>
                    <div className="space-y-3 text-foreground-600 dark:text-foreground-400">
                      <p>
                        Provide plenty of space around our brand assets. Make
                        them big or make them small, but give them room to
                        breathe. They shouldn't feel cramped or cluttered.
                      </p>
                      <p>
                        Maintain clear space around our logos equal to the
                        height of the logo icon. This ensures the logo has room
                        to breathe and maintains visual impact.
                      </p>
                      <p>
                        The minimum logo size should be 32px in height for
                        digital use and 0.5 inches for print to maintain
                        legibility.
                      </p>
                    </div>
                  </div>

                  <div className="rounded-2xl bg-warning-50 p-4 dark:border-warning-900 dark:bg-warning-950">
                    <h3 className="mb-2 text-lg font-semibold text-warning">
                      Don'ts
                    </h3>
                    <ul className="list-inside list-disc space-y-1 text-warning-800 dark:text-warning-300 text-sm">
                      <li>
                        Do not alter, rotate, or modify the logos in any way
                      </li>
                      <li>
                        Do not change the logo colors outside the approved
                        palette
                      </li>
                      <li>
                        Do not place logos on busy backgrounds that reduce
                        legibility
                      </li>
                      <li>Do not stretch or distort the logo proportions</li>
                      <li>
                        Do not use the logos to imply endorsement without
                        permission
                      </li>
                    </ul>
                  </div>

                  <div className="rounded-3xl bg-zinc-800 p-4 dark:border-foreground-800 dark:bg-foreground-950">
                    <p className="mb-3">
                      <strong className="text-zinc-300">Important:</strong> The
                      provided graphics are proprietary and protected under
                      intellectual property laws. Please do not alter these
                      files in any way, display these graphics in a way that
                      implies a relationship, affiliation, or endorsement by The
                      Experience Company of your product, service, or business,
                      or use these graphics as part of your own product,
                      business, or service's name.
                    </p>
                    <p className="text-zinc-300">
                      For questions or special requests, please{" "}
                      <Link
                        href="/contact"
                        className="text-primary hover:underline"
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
      )}
    </>
  );
}
