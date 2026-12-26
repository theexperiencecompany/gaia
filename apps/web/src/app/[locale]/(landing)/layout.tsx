import type { ReactNode } from "react";
import LandingLayoutShell from "@/components/layouts/LandingLayoutShell";
import JsonLd from "@/components/seo/JsonLd";
import { generateOrganizationSchema, generateWebSiteSchema } from "@/lib/seo";

/** The public site: every page declares the GAIA Organization and WebSite its schemas refer to by @id. */
export default function LocaleLandingLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <>
      <LandingLayoutShell>{children}</LandingLayoutShell>
      <JsonLd data={[generateOrganizationSchema(), generateWebSiteSchema()]} />
    </>
  );
}
