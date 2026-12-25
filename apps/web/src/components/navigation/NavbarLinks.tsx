"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { appConfig } from "@/config/appConfig";
import type { NavbarDropdown } from "@/hooks/ui/useNavbar";
import { track } from "@/lib/analytics";
import { cn } from "@/lib/utils";

const NAVBAR_ITEMS = [
  { type: "dropdown", label: "Product", menu: "product" },
  { type: "link", label: "Pricing", href: "/pricing" },
  { type: "link", label: "Docs", href: "https://docs.heygaia.io" },
  { type: "dropdown", label: "Resources", menu: "resources" },
] as const;

// Desktop nav links — one pass over the config, skipping the Home link.
export function NavbarNavLinks({ pathname }: Readonly<{ pathname: string }>) {
  const navLinks: ReactNode[] = [];
  for (const link of appConfig.links.main) {
    if (link.href === "/") continue;
    navLinks.push(
      <LinkButton
        key={link.href}
        size="sm"
        variant="ghost"
        shape={link.external ? "default" : "sharp"}
        inset="tight"
        tone={pathname === link.href ? "accent" : "body"}
        hoverTone={pathname === link.href ? "none" : "ink"}
        className="h-7.5 w-fit text-sm font-medium"
        href={link.href}
        {...(link.external
          ? { target: "_blank", rel: "noopener noreferrer" }
          : {})}
      >
        {link.icon}
        {link.label}
      </LinkButton>,
    );
  }

  return <div className="hidden items-center gap-1 sm:flex">{navLinks}</div>;
}

interface NavbarItemsProps {
  pathname: string;
  hoveredItem: string | null;
  onDropdownMouseEnter: (
    menu: NavbarDropdown,
    event: React.MouseEvent<HTMLButtonElement>,
  ) => void;
  onLinkMouseEnter: (label: string) => void;
}

export function NavbarItems({
  pathname,
  hoveredItem,
  onDropdownMouseEnter,
  onLinkMouseEnter,
}: Readonly<NavbarItemsProps>) {
  return (
    <div className="flex items-center gap-1 rounded-lg px-1 py-1">
      {NAVBAR_ITEMS.map((item) =>
        item.type === "link" ? (
          <Link
            key={item.href}
            href={item.href}
            className={`relative flex h-9 cursor-pointer items-center rounded-xl px-4 py-2 text-sm transition-colors hover:bg-tint ${pathname === item.href ? "text-accent" : "text-ink-body hover:text-ink"}`}
            onMouseEnter={() => {
              onLinkMouseEnter(item.label);
            }}
            onClick={() => {
              track("navigation:navbar_link_clicked", {
                label: item.label,
                href: item.href,
              });
            }}
          >
            <span className="relative z-10">{item.label}</span>
          </Link>
        ) : (
          <Press
            key={item.menu}
            className="relative flex h-9 cursor-pointer items-center rounded-xl px-4 py-2 text-sm text-ink capitalize transition-colors hover:text-ink"
            onMouseEnter={(event) => {
              onDropdownMouseEnter(item.menu, event);
            }}
          >
            {hoveredItem === item.menu && (
              <div className="absolute inset-0 h-full w-full rounded-xl bg-card font-medium!" />
            )}
            <div className="relative z-10 flex items-center gap-2">
              <span>
                {item.label.charAt(0).toUpperCase() + item.label.slice(1)}
              </span>
              <ChevronDown
                height={17}
                width={17}
                className={cn(
                  "transition duration-200",
                  hoveredItem === item.menu && "rotate-180",
                )}
              />
            </div>
          </Press>
        ),
      )}
    </div>
  );
}
