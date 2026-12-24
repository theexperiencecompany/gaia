import { CheckmarkCircle02Icon } from "@icons";

import { LinkCard } from "./LinkCard";

/** No usable token/platform in the URL: there is nothing to link. */
export function InvalidLinkCard() {
  return (
    <LinkCard>
      <p className="text-ink-muted">
        Invalid or expired link. Request a new one from your bot with{" "}
        <span className="font-mono text-ink-body">/auth</span>.
      </p>
    </LinkCard>
  );
}

interface LinkedSuccessCardProps {
  platformName: string;
}

/** The link landed: send the reader back to the platform they came from. */
export function LinkedSuccessCard({
  platformName,
}: Readonly<LinkedSuccessCardProps>) {
  return (
    <LinkCard>
      <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-full bg-success-soft">
        <CheckmarkCircle02Icon className="h-9 w-9 text-success" />
      </div>
      <h2 className="mb-2 text-xl font-semibold text-ink-strong">
        You&apos;re connected!
      </h2>
      <p className="text-sm text-ink-muted">
        Your {platformName} account is linked. Head back to {platformName} and
        say hi — GAIA&apos;s ready when you are.
      </p>
    </LinkCard>
  );
}
