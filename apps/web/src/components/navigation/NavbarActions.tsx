"use client";

import { Login02Icon, MessageMultiple02Icon } from "@icons";
import NumberFlow from "@number-flow/react";
import { Github, StarFilledIcon } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import {
  signupCtaDestination,
  signupCtaHref,
} from "@/features/auth/utils/signupCta";
import { track } from "@/lib/analytics";

interface NavbarActionsProps {
  isAuthenticated: boolean;
  stars: number;
  isStarsLoading: boolean;
}

export function NavbarActions({
  isAuthenticated,
  stars,
  isStarsLoading,
}: Readonly<NavbarActionsProps>) {
  const starsTiming = {
    duration: isStarsLoading ? 120 : 900,
    easing: isStarsLoading ? "linear" : "cubic-bezier(.2,.8,.2,1)",
  };

  return (
    <div className="hidden items-center gap-3 sm:flex">
      <LinkButton
        href="https://github.com/theexperiencecompany/gaia"
        target="_blank"
        rel="noopener noreferrer"
        variant="default-soft"
        size="sm"
        className="text-sm"
        onClick={() => {
          track("navigation:github_clicked", {
            source: "navbar",
          });
        }}
      >
        <Github className="size-4 fill-current" />
        <span className="lg:hidden">Star</span>
        <span className="hidden lg:inline">GitHub</span>
        <StarFilledIcon className="-mr-1 size-3.5" />
        <NumberFlow
          value={stars}
          className="tabular-nums"
          transformTiming={starsTiming}
          spinTiming={starsTiming}
        />
      </LinkButton>
      <LinkButton
        href={isAuthenticated ? "/c" : signupCtaHref()}
        size="sm"
        className="text-sm"
        onClick={() => {
          track("navigation:cta_clicked", {
            is_logged_in: isAuthenticated,
            destination: isAuthenticated ? "/c" : signupCtaDestination(),
          });
        }}
      >
        {isAuthenticated ? "Chat" : "Get Started"}
        {isAuthenticated ? (
          <MessageMultiple02Icon width={17} height={17} />
        ) : (
          <Login02Icon width={19} height={19} />
        )}
      </LinkButton>
    </div>
  );
}
