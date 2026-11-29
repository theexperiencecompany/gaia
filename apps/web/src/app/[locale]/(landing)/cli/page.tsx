import { CLI_INSTALL_COMMANDS } from "@shared/cli/command-manifest";
import type { Metadata } from "next";
import { EffectMarketingCliBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import {
  CLI_FAQS,
  CLI_REFERENCE_URL,
  SELFHOST_DOCS_URL,
  SELFHOST_REQUIREMENTS,
} from "./cliContent";
import { InstallPageClient } from "./InstallPageClient";

export const metadata: Metadata = generatePageMetadata({
  title: "Install GAIA: Self-Host It With One Command",
  description:
    "Self-host GAIA with one command: the installer sets up the GAIA CLI, then downloads GAIA and starts it. Keep it running with gaia status, doctor, update and backup.",
  path: "/cli",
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

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface InstallPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function InstallPage({
  searchParams,
}: Readonly<InstallPageProps>) {
  const { effect } = await searchParams;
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
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingCliBranch
          apiBaseUrl={API_BASE_URL}
          installCommands={CLI_INSTALL_COMMANDS}
          faqs={CLI_FAQS}
          requirements={SELFHOST_REQUIREMENTS}
          selfHostDocsUrl={SELFHOST_DOCS_URL}
          cliReferenceUrl={CLI_REFERENCE_URL}
          repoUrl={siteConfig.links.repo}
        />
      ) : (
        <InstallPageClient />
      )}
    </>
  );
}
