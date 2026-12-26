"use client";

import Image from "next/image";
import { useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { bounce } from "@/lib/bounce";

/** The share of a Mac icon's picture that the icon itself fills. */
const ICON_SHARE = 206 / 256;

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

interface AppIconProps {
  app: AppIconName;
  /** The icon's width in pixels. */
  size: number;
  /** Its place in the scene, so that no two turn into the same app. */
  turn: number;
}

/** An app's icon that grows when pointed at; each click makes it bounce and turns it into another app. */
export function AppIcon({ app: first, size, turn }: Readonly<AppIconProps>) {
  const iconRef = useRef<HTMLImageElement>(null);
  const [pokes, setPokes] = useState(0);
  const app = pokes
    ? NEXT_UP[(turn + (pokes - 1) * STEP) % NEXT_UP.length]
    : first;
  const picture = Math.round(size / ICON_SHARE);
  return (
    <Press
      aria-label={APPS[app]}
      onPress={() => {
        setPokes(pokes + 1);
        bounce(iconRef.current);
      }}
      // The area around it is room to miss by, for a finger.
      className="relative block rounded-app-icon transition-[scale] duration-300 ease-back before:absolute before:-inset-2 hover:scale-110 active:scale-92 motion-reduce:transition-none"
      style={{ width: size, height: size }}
    >
      <Image
        ref={iconRef}
        src={`/images/icons/macos/${app}.webp`}
        alt=""
        width={picture}
        height={picture}
        draggable={false}
        className="absolute top-1/2 left-1/2 -translate-1/2 max-w-none select-none"
        style={{
          width: picture,
          height: picture,
        }}
      />
    </Press>
  );
}
