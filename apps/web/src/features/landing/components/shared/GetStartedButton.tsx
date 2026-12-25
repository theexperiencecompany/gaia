"use client";

import type { ReactNode } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import { buttonVariants } from "@/components/shared/buttonVariants";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { track } from "@/lib/analytics";

/** The main button of a public page: to sign-up, or into the app for someone signed in. */
export default function GetStartedButton({
  text = "Get Started",
  size = "md",
}: Readonly<{
  text?: ReactNode;
  size?: "md" | "lg";
}>) {
  return (
    <SiteLink
      href={signupCtaHref()}
      className={buttonVariants({ variant: "primary", size })}
      onClick={() =>
        track("cta:get_started_clicked", { has_small_text: false })
      }
    >
      {text}
    </SiteLink>
  );
}
