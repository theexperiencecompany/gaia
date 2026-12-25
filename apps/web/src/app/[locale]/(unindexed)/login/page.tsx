import "../../../styles/marketing.css";
import type { Metadata } from "next";

import { LoginView } from "@/features/auth/components/LoginView";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Login",
  description:
    "Sign in to your GAIA account. Access your personal AI assistant to manage tasks, emails, calendar, goals, and boost your productivity.",
  path: "/login",
  keywords: ["GAIA Login", "Sign In", "Account Access", "User Login"],
  noIndex: true,
});

/** Reads nothing from the request, so GAIA Cloud serves it saved. A visit with something in its query gets ./return. */
export default function LoginPage() {
  return <LoginView />;
}
