"use client";

import { PackageOpenIcon } from "@icons";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { track } from "@/lib/analytics";
import { useWhatsNewStore } from "@/stores/whatsNewStore";
import { useReleases } from "../hooks/useReleases";
import { formatReleaseDate } from "../utils/formatReleaseDate";

const VISIBLE_COUNT = 3;

interface WhatsNewTimelineMenuProps {
  onClose?: () => void;
}

export function WhatsNewTimelineMenu({
  onClose,
}: Readonly<WhatsNewTimelineMenuProps>) {
  const { releases, unseen, isLoading } = useReleases();
  const openModal = useWhatsNewStore((s) => s.openModal);

  if (isLoading || releases.length === 0) return null;

  const visible = releases.slice(0, VISIBLE_COUNT);

  const handleItemClick = (idx: number) => {
    track("whats_new:card_clicked", {
      releaseId: visible[idx]?.id,
      index: idx,
      source: "settings_menu",
    });
    openModal(idx);
    onClose?.();
  };

  const handleViewAll = () => {
    track("whats_new:card_clicked", {
      source: "settings_menu_view_all",
    });
    openModal(0);
    onClose?.();
  };

  return (
    <div style={{ width: "260px" }} className="py-2">
      <p className="mb-1.5 px-3 text-2xs font-semibold text-ink-ghost">
        Recent updates
      </p>

      <ul className="px-3">
        {visible.map((release, idx) => {
          const isUnseen = unseen.some((u) => u.id === release.id);
          const isLast = idx === visible.length - 1;

          return (
            <li key={release.id} className="relative">
              <Press
                className="group flex w-full cursor-pointer gap-x-2.5 rounded-xl px-1.5 transition-colors hover:bg-tint"
                onPress={() => handleItemClick(idx)}
              >
                {/* Dot column */}
                <div className="relative top-2 mr-3 flex flex-col items-center">
                  <div
                    className={[
                      "z-10 mt-1 size-3 shrink-0 rounded-full border transition-transform group-hover:scale-125",
                      idx === 0
                        ? "border-accent bg-accent"
                        : "border-line-strong bg-ink-ghost",
                    ].join(" ")}
                  />
                  {!isLast && <div className="w-px flex-1 bg-control" />}
                </div>

                {/* Content */}
                <div className="flex min-w-0 flex-1 flex-col gap-0.5 py-2 text-left">
                  <span className="flex items-center gap-1.5">
                    <span className="text-xs font-medium leading-snug text-ink-body transition-colors group-hover:text-ink-strong">
                      {release.title}
                    </span>
                    {isUnseen && (
                      <span className="inline-block size-1.5 shrink-0 rounded-full bg-accent" />
                    )}
                  </span>
                  <span className="text-3xs tabular-nums text-ink-faint transition-colors group-hover:text-ink-muted">
                    {formatReleaseDate(release.date)}
                  </span>
                </div>
              </Press>
            </li>
          );
        })}
      </ul>

      {/* Footer */}
      <div className="px-3">
        <GaiaButton
          variant="ghost"
          size="sm"
          onPress={handleViewAll}
          tone="faint"
          className="justify-start"
        >
          <PackageOpenIcon className="size-4 shrink-0" />
          View all releases
        </GaiaButton>
      </div>
    </div>
  );
}
