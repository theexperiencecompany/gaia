import "../../../styles/marketing.css";
import type { Metadata } from "next";

import { GuestWelcome } from "@/features/pricing/components/GuestWelcome";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Welcome: Create Your Account",
  description:
    "Your payment went through. Create your GAIA account to start using your proactive AI assistant for email, calendar, tasks and workflows.",
  path: "/welcome",
  noIndex: true,
});

export default function WelcomePage() {
  return <GuestWelcome />;
}
