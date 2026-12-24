"use client";

import type { ReactNode } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import {
  RaisedButton,
  type RaisedButtonTone,
} from "@/components/ui/raised-button";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { track } from "@/lib/analytics";

export default function GetStartedButton({
  small_text = false,
  text = "Get Started",
  tone = "accent",
  size = "default",
  href = signupCtaHref(),
}: Readonly<{
  small_text?: boolean;
  text?: ReactNode;
  tone?: RaisedButtonTone;
  size?: "default" | "large";
  href?: string;
}>) {
  return (
    <div className="relative z-2 flex flex-col items-center gap-4 group">
      <SiteLink href={href}>
        <RaisedButton
          className={`${size === "large" ? "text-base" : ""} group duration-400 ease-out hover:scale-110`}
          shape={size === "large" ? "large" : "default"}
          tone={tone}
          onClick={() => {
            track("cta:get_started_clicked", {
              has_small_text: small_text,
            });
          }}
        >
          <span className="px-3">{text}</span>
        </RaisedButton>
      </SiteLink>

      {small_text && (
        <div className="text-xs font-light text-on-bright">
          Secure payment · Cancel anytime.
        </div>
      )}
    </div>
  );
}
