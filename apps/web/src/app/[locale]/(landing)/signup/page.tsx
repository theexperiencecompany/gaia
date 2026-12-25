import "../../../styles/marketing.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
import { getSetupStatusServer } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { RegistrationClosedNotice } from "@/features/auth/components/RegistrationClosedNotice";
import { SignInCard } from "@/features/auth/components/SignInCard";
import { SignupForm } from "@/features/auth/components/SignupForm";
import {
  resolveSignupMode,
  type SignupMode,
} from "@/features/auth/utils/signupMode";
import { isSelfhostWeb } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generatePageMetadata,
  generateWebPageSchema,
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

const LOCAL_SIGNUP_SUBTITLES: Record<SignupMode, string> = {
  first_account: "Set up the administrator account for this GAIA instance.",
  member: "Join this GAIA instance.",
  closed: "This GAIA instance is invite only.",
};

interface SignupPageProps {
  searchParams: Promise<{ invite?: string }>;
}

// Self-host instances run local email/password auth. On GAIA Cloud signing up and signing in are
// one card; this page keeps its own address for visitors who arrive from search.
export default async function SignupPage({
  searchParams,
}: Readonly<SignupPageProps>) {
  const status = isSelfhostWeb() ? await getSetupStatusServer() : null;
  if (status?.auth_mode === "local") {
    const { invite } = await searchParams;
    const mode = resolveSignupMode(status, invite);
    return (
      <AuthShell
        pose={mode === "closed" ? "door" : "party"}
        title={
          mode === "closed" ? "Sign-ups are closed" : "Create your account"
        }
        subtitle={LOCAL_SIGNUP_SUBTITLES[mode]}
      >
        {mode === "closed" ? (
          <RegistrationClosedNotice />
        ) : (
          <SignupForm
            invite={invite}
            redirectTo={mode === "first_account" ? "/setup" : "/redirect"}
          />
        )}
      </AuthShell>
    );
  }

  return (
    <>
      <JsonLd
        data={[
          generateWebPageSchema(TITLE, DESCRIPTION, PAGE_URL, BREADCRUMBS),
          generateBreadcrumbSchema(BREADCRUMBS),
        ]}
      />
      <SignInCard hasFailed={false} />
    </>
  );
}
