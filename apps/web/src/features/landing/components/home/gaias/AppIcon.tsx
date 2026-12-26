"use client";

import Image from "next/image";
import { useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { bounce } from "@/lib/bounce";
import { cn } from "@/lib/utils";

/** The share of a Mac icon's picture that the icon itself fills. */
const ICON_SHARE = 206 / 256;
/** A soft picture is that much larger, so its blur has room to run out in. */
const SOFT_ROOM = 4 / 3;

const APPS = {
  airtable: "Airtable",
  asana: "Asana",
  calendar: "Calendar",
  clickup: "ClickUp",
  discord: "Discord",
  drive: "Google Drive",
  figma: "Figma",
  github: "GitHub",
  hubspot: "HubSpot",
  imessage: "iMessage",
  instagram: "Instagram",
  mail: "Mail",
  notion: "Notion",
  slack: "Slack",
  teams: "Microsoft Teams",
  telegram: "Telegram",
  todoist: "Todoist",
  trello: "Trello",
  whatsapp: "WhatsApp",
  zoom: "Zoom",
} as const;

export type AppIconName = keyof typeof APPS;

/** What the apps of a scene turn into, one after the other. */
const NEXT_UP: readonly AppIconName[] = [
  "github",
  "drive",
  "discord",
  "figma",
  "hubspot",
  "zoom",
  "trello",
  "imessage",
  "instagram",
  "airtable",
  "teams",
  "asana",
  "clickup",
];
/** Shares no factor with the list's length, so an app only comes back once all have been. */
const STEP = 5;

/** How far out of focus it hangs. The blur is in its picture, so it costs nothing to draw. */
const SOFT_PICTURES = {
  mid: (app: AppIconName) => `/images/icons/macos/mid/${app}.webp`,
  far: (app: AppIconName) => `/images/icons/macos/far/${app}.webp`,
};

interface AppIconProps {
  app: AppIconName;
  /** The icon's width in pixels. */
  size: number;
  /** Its place in the scene, so that no two turn into the same app. */
  turn: number;
  /** Out of focus until it is pointed at. */
  softness?: keyof typeof SOFT_PICTURES | undefined;
}

/** An app's icon that grows when pointed at; each click makes it bounce and turns it into another app. */
export function AppIcon({
  app: first,
  size,
  turn,
  softness,
}: Readonly<AppIconProps>) {
  const iconRef = useRef<HTMLSpanElement>(null);
  const [pokes, setPokes] = useState(0);
  const app = pokes
    ? NEXT_UP[(turn + (pokes - 1) * STEP) % NEXT_UP.length]
    : first;
  const picture = Math.round(size / ICON_SHARE);
  const soft = Math.round(picture * SOFT_ROOM);
  return (
    <Press
      aria-label={APPS[app]}
      onPress={() => {
        setPokes(pokes + 1);
        bounce(iconRef.current);
      }}
      // The area around it is room to miss by, for a finger.
      className="group/app relative block rounded-app-icon transition-[scale] duration-300 ease-back before:absolute before:-inset-2 hover:scale-110 active:scale-92 motion-reduce:transition-none"
      style={{ width: size, height: size }}
    >
      <span ref={iconRef} className="block size-full">
        {softness && (
          <Image
            src={SOFT_PICTURES[softness](app)}
            alt=""
            width={soft}
            height={soft}
            draggable={false}
            className="absolute top-1/2 left-1/2 -translate-1/2 max-w-none select-none transition-opacity duration-200 group-hover/app:opacity-0 group-focus-visible/app:opacity-0"
            style={{ width: soft, height: soft }}
          />
        )}
        <Image
          src={`/images/icons/macos/${app}.webp`}
          alt=""
          width={picture}
          height={picture}
          draggable={false}
          className={cn(
            "absolute top-1/2 left-1/2 -translate-1/2 max-w-none select-none transition-opacity duration-200",
            softness &&
              "opacity-0 group-hover/app:opacity-100 group-focus-visible/app:opacity-100",
          )}
          style={{ width: picture, height: picture }}
        />
      </span>
    </Press>
  );
}
