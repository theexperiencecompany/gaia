import "../../../styles/marketing.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
import { SignInCard } from "@/features/auth/components/SignInCard";
import {
  generateBreadcrumbSchema,
  generateOrganizationSchema,
  generatePageMetadata,
  generateWebPageSchema,
  generateWebSiteSchema,
  siteConfig,
} from "@/lib/seo";

const TITLE = "Sign Up for GAIA: Your Proactive Personal AI Assistant";
const DESCRIPTION =
  "Create your GAIA account and get a proactive AI assistant that handles your email, calendar, tasks and workflows, and acts before you have to ask.";
const PAGE_URL = `${siteConfig.url}/signup`;
const BREADCRUMBS = [
  { name: "Home", url: siteConfig.url },
  { name: "Sign Up", url: PAGE_URL },
];

export const metadata: Metadata = generatePageMetadata({
  title: TITLE,
  description: DESCRIPTION,
  path: "/signup",
  card: { title: "Meet your GAIA", pose: "party" },
  keywords: ["GAIA sign up", "create GAIA account", "AI assistant sign up"],
});

// On GAIA Cloud signing up and signing in are one card; this page keeps its own address for
// visitors who arrive from search.
export default async function SignupPage({
  searchParams,
}: Readonly<{ searchParams: Promise<{ invite?: string }> }>) {
  // Written out, not isSelfhostWeb(): the build then drops the branch, and its code, from GAIA Cloud.
  if (process.env.NEXT_PUBLIC_GAIA_SELFHOST === "true") {
    const { SelfhostSignup } = await import(
      "@/features/auth/components/SelfhostSignup"
    );
    return <SelfhostSignup invite={(await searchParams).invite} />;
  }

  return (
    <>
      <JsonLd
        data={[
          generateWebPageSchema(TITLE, DESCRIPTION, PAGE_URL, BREADCRUMBS),
          generateBreadcrumbSchema(BREADCRUMBS),
          generateOrganizationSchema(),
          generateWebSiteSchema(),
        ]}
      />
      <SignInCard hasFailed={false} />
    </>
  );
}
