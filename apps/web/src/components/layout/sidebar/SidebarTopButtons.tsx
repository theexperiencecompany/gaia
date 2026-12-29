"use client";

import type { EventProperties } from "@gaia/shared/analytics/events";
import { Tooltip } from "@heroui/react";
import {
  // Calendar03Icon, // Temporarily disabled
  CheckListIcon,
  ConnectIcon,
  Home11Icon,
  MessageMultiple02Icon,
  News01Icon,
  ZapIcon,
} from "@icons";
import { toMajorUnits } from "@shared/utils/money";
import React from "react";
import { ChevronLeft } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { ShortcutKeysDisplay } from "@/config/keyboardShortcuts";
import { getNavigationShortcut } from "@/config/keyboardShortcutsData";
import { handleClientChatLinkClick } from "@/features/chat/utils/chatNavigation";
import { paywallCopyFor } from "@/features/pricing/constants";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { usePaywallAction } from "@/features/pricing/hooks/usePaywallAction";
import { useProMonthlyPlan } from "@/features/pricing/hooks/useProMonthlyPlan";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { usePathname } from "@/i18n/navigation";
import { track } from "@/lib/analytics";
import { SidebarPromo } from "./SidebarPromo";

type SidebarNavigation = EventProperties["navigation:sidebar_clicked"];

interface SidebarButton {
  route: SidebarNavigation["destination"];
  icon: React.JSX.Element;
  label: SidebarNavigation["label"];
}

const buttonData: SidebarButton[] = [
  {
    route: "/dashboard",
    icon: <Home11Icon />,
    label: "Home",
  },
  {
    route: "/todos",
    icon: <CheckListIcon />,
    label: "Tasks",
  },
  {
    route: "/integrations",
    icon: <ConnectIcon />,
    label: "Integrations",
  },
  {
    route: "/workflows",
    icon: <ZapIcon />,
    label: "Workflows",
  },
  {
    route: "/briefings",
    icon: <News01Icon />,
    label: "Briefings",
  },
  {
    route: "/c",
    icon: <MessageMultiple02Icon />,
    label: "Chats",
  },
];

export default function SidebarTopButtons() {
  const pathname = usePathname();
  const { isPaid, isUnknown, hasEverSubscribed, paymentFailed } = useIsPaid();
  // Self-host instances have no billing — the promo makes no sense there.
  const billingHidden = !useDeployment().bills;
  const showPromo = !billingHidden && !isUnknown && !isPaid;
  const { plan: monthlyPlan, isLoading: isPriceLoading } =
    useProMonthlyPlan(showPromo);
  const act = usePaywallAction();

  const price = monthlyPlan
    ? toMajorUnits(monthlyPlan.amount, monthlyPlan.currency)
    : null;

  // In settings, the app nav is noise — a single "Back to chats" is all you need.
  if (pathname.startsWith("/settings")) {
    return (
      <LinkButton
        href="/c"
        size="sm"
        variant="nav"
        tone="muted"
        hoverTone="body"
        className="w-full justify-start gap-2 text-sm"
      >
        <ChevronLeft className="size-4" />
        Back to chats
      </LinkButton>
    );
  }

  const isRouteActive = (route: string) => {
    if (route === "/c") {
      return pathname === "/c" || pathname.startsWith("/c/");
    }
    return pathname === route || pathname.startsWith(`${route}/`);
  };

  return (
    <div className="flex flex-col">
      {/* Only show Upgrade to Pro button when billing is enabled, the plan is
          known and the user doesn't have an active subscription — never while
          unknown, or a paying user on a cold cache briefly sees the free-tier
          promo. Self-host instances have no billing at all. */}
      {!billingHidden && !isUnknown && !isPaid && (
        <SidebarPromo
          price={price}
          isPriceLoading={isPriceLoading}
          copy={paywallCopyFor({ hasEverSubscribed, paymentFailed })}
          onUpgrade={() => act({ dismissible: true, source: "sidebar" })}
        />
      )}

      <div className="flex w-full flex-col gap-0.5">
        {buttonData.map(({ route, icon, label }) => {
          const shortcut = getNavigationShortcut(route);

          return (
            <div key={route + label} className="relative">
              <Tooltip delay={0} closeDelay={0}>
                <LinkButton
                  href={route}
                  size="sm"
                  variant={isRouteActive(route) ? "nav-active" : "nav"}
                  tone={isRouteActive(route) ? "body" : "muted"}
                  hoverTone={isRouteActive(route) ? "none" : "body"}
                  className="w-full justify-start text-sm"
                  onClick={(event) => {
                    track("navigation:sidebar_clicked", {
                      destination: route,
                      label,
                    });
                    if (route === "/c") {
                      handleClientChatLinkClick(event, null);
                    }
                  }}
                >
                  <div className="flex w-full items-center gap-2">
                    <div className="flex w-4.25 min-w-4.25 items-center justify-center">
                      <span className="text-xs">
                        {React.cloneElement(icon, {
                          width: 18,
                          height: 18,
                        })}
                      </span>
                    </div>
                    <span className="w-[calc(100%-45px)] max-w-50 truncate text-left">
                      {label}
                    </span>
                  </div>
                </LinkButton>
                <Tooltip.Content placement="right" offset={1} showArrow>
                  {shortcut ? (
                    <span className="flex items-center gap-2 text-sm text-ink-muted font-light py-1 px-2">
                      <span className="text-xs">Go to {label}</span>
                      <ShortcutKeysDisplay keys={shortcut.keys} />
                    </span>
                  ) : (
                    label
                  )}
                </Tooltip.Content>
              </Tooltip>
            </div>
          );
        })}
      </div>
    </div>
  );
}
