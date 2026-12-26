import {
  AppIcon,
  type AppIconName,
} from "@/features/landing/components/home/gaias/AppIcon";

interface InRow {
  app: AppIconName;
  size: number;
  tilt: number;
  /** How far it hangs below the row, in pixels. */
  drop: number;
}

const ROW: readonly InRow[] = [
  { app: "todoist", size: 34, tilt: -10, drop: 14 },
  { app: "mail", size: 46, tilt: 7, drop: 0 },
  { app: "notion", size: 40, tilt: -6, drop: 18 },
  { app: "calendar", size: 54, tilt: 4, drop: 2 },
  { app: "slack", size: 42, tilt: -8, drop: 20 },
  { app: "github", size: 46, tilt: 8, drop: 0 },
  { app: "whatsapp", size: 34, tilt: -7, drop: 16 },
];

/** The apps in a loose row, where the page has no margins for them to hang in. */
export function AppRow() {
  return (
    <div className="flex items-start justify-center gap-2.5 pb-5">
      {ROW.map(({ app, size, tilt, drop }) => (
        <div
          key={app}
          className="relative"
          style={{ top: drop, rotate: `${tilt}deg` }}
        >
          <AppIcon app={app} size={size} />
        </div>
      ))}
    </div>
  );
}
