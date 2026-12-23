"use client";

import { Tooltip } from "@heroui/react";
import { CheckmarkBadge01Icon } from "@icons";
import { ScrollArea } from "@radix-ui/react-scroll-area";
import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { DUMMY_NOTIFICATIONS, ease } from "./demoConstants";

interface DemoNotificationsPopoverProps {
  open: boolean;
  onClose: () => void;
}

// Mirrors real NotificationCenter — Tabs (Unread/All) + NotificationItem styling
export default function DemoNotificationsPopover({
  open,
  onClose,
}: DemoNotificationsPopoverProps) {
  const [activeTab, setActiveTab] = useState<"unread" | "all">("unread");
  const unreadNotifications = DUMMY_NOTIFICATIONS.filter((n) => n.unread);
  const shown =
    activeTab === "unread" ? unreadNotifications : DUMMY_NOTIFICATIONS;

  return (
    <AnimatePresence>
      {open && (
        <>
          {/* Click-outside backdrop */}
          <div
            className="fixed inset-0 z-menu"
            onClick={onClose}
            onKeyDown={(e) => e.key === "Escape" && onClose()}
          />

          <m.div
            initial={{ opacity: 0, y: -8, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.96 }}
            transition={{ duration: 0.15, ease }}
            className={surfaceVariants({
              pad: "none",
              className:
                "absolute right-2 top-12 z-menu w-96 overflow-hidden border border-line-strong p-0 shadow-floating",
            })}
          >
            {/* Tabs — mirrors HeroUI Tabs underlined */}
            <div className="flex w-full border-b border-line-strong">
              {(["unread", "all"] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setActiveTab(tab)}
                  className={`flex flex-1 items-center justify-center gap-2 px-4 py-3 text-sm transition-colors ${activeTab === tab ? "border-b-2 border-accent text-ink-strong" : "text-ink-muted hover:text-ink-body"}`}
                >
                  <span className="capitalize">{tab}</span>
                  {tab === "unread" && unreadNotifications.length > 0 && (
                    <span className="flex h-4 w-4 items-center justify-center rounded-full bg-accent text-3xs font-medium text-on-bright">
                      {unreadNotifications.length}
                    </span>
                  )}
                </button>
              ))}
            </div>

            {/* Notification list — exact NotificationItem styling */}
            <ScrollArea className="h-[50vh] w-full">
              <div className="w-full space-y-2 p-3">
                {shown.map((n) => (
                  <div
                    key={n.id}
                    className={surfaceVariants({
                      tone: "inset",
                      className: "w-full",
                    })}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <h4 className="max-w-62.5 truncate text-sm font-medium text-ink">
                            {n.title}
                          </h4>
                          {n.unread && (
                            <div className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
                          )}
                        </div>
                        <p className="my-1 line-clamp-2 text-left text-sm font-light text-ink-muted">
                          {n.body}
                        </p>
                        <div className="mt-1 flex items-center gap-2 text-xs text-ink-ghost">
                          <span>{n.time}</span>
                          <span className="rounded-full bg-chip px-2 py-0.5 text-xs capitalize text-ink-muted">
                            {n.tag}
                          </span>
                        </div>
                      </div>
                      {n.unread && (
                        <div className="flex shrink-0 items-center gap-1">
                          <Tooltip>
                            <GaiaButton
                              variant="default-soft"
                              size="sm"
                              isIconOnly
                              aria-label="Mark as read"
                            >
                              <CheckmarkBadge01Icon className="h-3.5 w-3.5" />
                            </GaiaButton>

                            <Tooltip.Content>Mark as read</Tooltip.Content>
                          </Tooltip>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </ScrollArea>

            {/* Footer */}
            <div className="flex w-full items-center justify-evenly gap-3 p-3">
              <GaiaButton variant="default-solid" size="sm" fullWidth>
                Mark all as read
              </GaiaButton>
              <GaiaButton size="sm" variant="outline" fullWidth>
                View all notifications
              </GaiaButton>
            </div>
          </m.div>
        </>
      )}
    </AnimatePresence>
  );
}
