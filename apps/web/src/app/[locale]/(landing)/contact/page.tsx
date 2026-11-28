import type { Metadata } from "next";

import { EffectMarketingContactBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import ContactForm from "@/features/contact/components/ContactForm";
import ContactSidebar from "@/features/contact/components/ContactSidebar";
import { SUPPORT_REQUEST_TYPES } from "@/features/support/constants/supportConstants";
import {
  generateBreadcrumbSchema,
  generateContactPageSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

const title = "Contact the GAIA Team: Get Help or Send Feedback";
const description =
  "Get in touch with the GAIA team for support, feature requests, partnerships, or general inquiries. We're here to help you maximize your productivity with AI.";

/** The `?effect=1` preview's API origin, the same base the other ports use. */
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export const metadata: Metadata = generatePageMetadata({
  title,
  description,
  path: "/contact",
  keywords: [
    "Contact GAIA",
    "Customer Support",
    "AI Assistant Help",
    "Technical Support",
    "Feature Requests",
    "Partnerships",
  ],
});

export default async function ContactPage({
  searchParams,
}: {
  searchParams: Promise<{
    effect?: string;
    type?: string;
    title?: string;
    description?: string;
  }>;
}) {
  const params = await searchParams;
  const validTypes = Object.values(SUPPORT_REQUEST_TYPES) as string[];
  const initialType =
    params.type && validTypes.includes(params.type) ? params.type : undefined;
  const contactSchema = generateContactPageSchema();
  const webPageSchema = generateWebPageSchema(
    title,
    description,
    `${siteConfig.url}/contact`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Contact", url: `${siteConfig.url}/contact` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Contact", url: `${siteConfig.url}/contact` },
  ]);

  return (
    <>
      <JsonLd data={[contactSchema, webPageSchema, breadcrumbSchema]} />
      {params.effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingContactBranch
          apiBaseUrl={API_BASE_URL}
          turnstileSiteKey={process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ?? ""}
          initialType={initialType ?? ""}
          initialTitle={params.title ?? ""}
          initialDescription={params.description ?? ""}
        />
      ) : (
        <div className="flex min-h-screen w-full flex-col items-center justify-center bg-linear-to-b from-zinc-900 to-black px-4 py-16 sm:px-6 lg:px-8">
          <header className="text-center">
            <h1 className="font-serif text-4xl sm:text-6xl lg:text-8xl font-light tracking-tight text-balance">
              Contact us
            </h1>
            <p className="mt-3 text-foreground-500">
              Get in touch with our team for support, feature requests, or
              general inquiries.
            </p>
          </header>

          <section className="mt-16 grid w-full max-w-5xl gap-10 md:grid-cols-[250px_1fr]">
            <aside className="border-zinc-800 md:border-r md:pr-10">
              <ContactSidebar />
            </aside>

            <section>
              <h2 id="inquiries-heading" className="mb-4 text-lg font-medium">
                Send us a message
              </h2>
              <ContactForm
                aria-labelledby="inquiries-heading"
                initialType={initialType}
                initialTitle={params.title}
                initialDescription={params.description}
              />
            </section>
          </section>
        </div>
      )}
    </>
  );
}
