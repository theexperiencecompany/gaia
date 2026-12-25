import { PageGaia } from "@/components/shared/PageGaia";
import "../../../styles/marketing.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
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

export const metadata: Metadata = generatePageMetadata({
  title,
  description,
  path: "/contact",
  card: { title: "Talk to us", pose: "plane" },
  markdown: true,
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
}: Readonly<{
  searchParams: Promise<{
    type?: string;
    title?: string;
    description?: string;
  }>;
}>) {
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
      <div className="flex w-full flex-col items-center px-3 pt-32 pb-16 sm:px-6">
        <header className="text-center">
          <PageGaia pose="ring" />
          <h1 className="title-page">Contact us</h1>
          <p className="mt-4 text-balance text-lg text-ink-muted">
            Get in touch with our team for support, feature requests, or general
            inquiries.
          </p>
        </header>

        <section className="mt-12 grid w-full max-w-6xl gap-4 lg:grid-cols-[1.75fr_1fr]">
          <section className="rounded-[2.75rem] bg-panel p-6 sm:p-10">
            <h2 id="inquiries-heading" className="title-part mb-6">
              Send us a message
            </h2>
            <ContactForm
              initialType={initialType}
              initialTitle={params.title}
              initialDescription={params.description}
            />
          </section>

          <aside className="rounded-[2.75rem] bg-panel p-6 sm:p-10">
            <ContactSidebar />
          </aside>
        </section>
      </div>
    </>
  );
}
