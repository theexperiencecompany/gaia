"use client";

import { Chip } from "@heroui/react";
import { usePathname } from "next/navigation";

import { LinkButton } from "@/components/shared/LinkButton";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import {
  BILLING_ONLY_SETTINGS_KEYS,
  DESKTOP_ONLY_SETTINGS_KEYS,
  isSettingsSectionAllowed,
  settingsPageItems,
} from "@/features/settings/config/settingsConfig";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useElectron } from "@/hooks/useElectron";

export default function SettingsSidebar() {
  const pathname = usePathname();
  const { isElectron } = useElectron();

  // Self-host instances have no billing — the entries make no sense there.
  const billingHidden = !useDeployment().bills;
  const role = useCurrentUser()?.role;

  const visibleItems = settingsPageItems.filter(
    (item) =>
      (isElectron || !DESKTOP_ONLY_SETTINGS_KEYS.has(item.key)) &&
      !(billingHidden && BILLING_ONLY_SETTINGS_KEYS.has(item.key)) &&
      isSettingsSectionAllowed(item.key, role),
  );

  return (
    <div className="flex h-full max-w-70 flex-col border-t-1 border-line pt-3">
      <nav className="flex-1 space-y-1">
        {visibleItems.map((item) => {
          if (!item.href) return null;
          // Match the section itself or any sub-route of it (e.g. the pairing
          // page under /settings/devices). `endsWith` rather than `startsWith`
          // because a non-default locale prefixes the path.
          const isActive =
            pathname.endsWith(item.href) || pathname.includes(`${item.href}/`);
          const Icon = item.icon;

          const label = (
            <>
              {item.iconElement ??
                (Icon && (
                  <Icon
                    className="mr-1 h-5 w-5 transition-colors"
                    color="currentColor"
                  />
                ))}
              <span className="text-sm">{item.label}</span>
              {item.isNew && (
                <Chip size="sm" variant="soft" color="success">
                  New
                </Chip>
              )}
            </>
          );
          const prepare = () => {
            item.preload?.();
          };

          return isActive ? (
            <LinkButton
              key={item.key}
              href={item.href}
              size="sm"
              variant="nav-accent"
              className="group flex w-full justify-start"
            >
              {label}
            </LinkButton>
          ) : (
            <LinkButton
              key={item.key}
              href={item.href}
              onMouseEnter={prepare}
              onFocus={prepare}
              size="sm"
              variant="nav"
              tone="muted"
              hoverTone="strong"
              className="group flex w-full justify-start"
            >
              {label}
            </LinkButton>
          );
        })}
      </nav>
    </div>
  );
}
