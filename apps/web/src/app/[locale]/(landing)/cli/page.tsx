import "../../../styles/marketing.css";
import type { Metadata } from "next";
import JsonLd from "@/components/seo/JsonLd";
import { CLI_FAQS } from "@/features/landing/data/cliContent";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { InstallPageClient } from "./InstallPageClient";

export const metadata: Metadata = generatePageMetadata({
  title: "Install GAIA: Self-Host It With One Command",
  description:
    "Self-host GAIA with one command: the installer sets up the GAIA CLI, downloads GAIA and starts it. Keep it running with gaia status, doctor, update and backup.",
  path: "/cli",
  card: { title: "Your own GAIA, on your own machine", pose: "coder" },
  markdown: true,
  keywords: [
    "GAIA CLI",
    "Install GAIA",
    "Self-host GAIA",
    "Self-hosted AI assistant",
    "GAIA installer",
    "gaia up",
    "Docker",
    "Command Line",
  ],
});

export default function InstallPage() {
  const webPageSchema = generateWebPageSchema(
    "Install GAIA",
    "Self-host GAIA with one command, then manage it with the GAIA CLI",
    `${siteConfig.url}/cli`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Install", url: `${siteConfig.url}/cli` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Install", url: `${siteConfig.url}/cli` },
  ]);

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          generateFAQSchema(CLI_FAQS),
          generateProductSchema(),
        ]}
      />
      <InstallPageClient />
    </>
  );
}
