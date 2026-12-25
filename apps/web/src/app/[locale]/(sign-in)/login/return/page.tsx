import "../../../../styles/marketing.css";

import { LoginView } from "@/features/auth/components/LoginView";
import { isSafeInternalPath } from "@/lib/url-safety";

export { metadata } from "../page";

/** What middleware.ts serves at /login?return_url=… and /login?error=…. */
export default async function LoginReturnPage({
  searchParams,
}: Readonly<{
  searchParams: Promise<{ return_url?: string; error?: string }>;
}>) {
  const { return_url: returnUrl, error } = await searchParams;
  // URL-parser validation rejects `//evil.com`, `/\evil.com`, and
  // whitespace/control-character smuggling (`/\t/evil.com`).
  const isSafe = returnUrl !== undefined && isSafeInternalPath(returnUrl);
  return (
    <LoginView
      returnUrl={isSafe ? returnUrl : undefined}
      hasFailed={error !== undefined}
    />
  );
}
