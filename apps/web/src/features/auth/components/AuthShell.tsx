import type { ReactNode } from "react";
import { PageGaia } from "@/components/shared/PageGaia";
import type { PagePose } from "@/config/livingPoses";

interface AuthShellProps {
  pose: PagePose;
  title: string;
  subtitle: string;
  children: ReactNode;
}

/** The sign-in and sign-up pages of a self-hosted server. */
export function AuthShell({
  pose,
  title,
  subtitle,
  children,
}: Readonly<AuthShellProps>) {
  return (
    <div className="flex min-h-[80vh] w-full flex-col items-center justify-center px-6 pt-32 pb-16">
      <PageGaia pose={pose} />
      <h1 className="title-page text-center">{title}</h1>
      <p className="mt-4 text-center text-lg text-ink-muted sm:text-xl">
        {subtitle}
      </p>
      <div className="mt-9 w-full max-w-sm">{children}</div>
    </div>
  );
}
