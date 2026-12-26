import {
  AppIcon,
  type AppIconName,
} from "@/features/landing/components/home/gaias/AppIcon";
import {
  type Friend,
  FriendGaia,
} from "@/features/landing/components/home/gaias/FriendGaia";
import { GaiaOrb } from "@/features/landing/components/home/gaias/GaiaOrb";
import { cn } from "@/lib/utils";

export interface Scattered {
  /** An app; without one it is a GAIA, in a skin of the visit unless it is a friend. */
  app?: AppIconName;
  friend?: Friend;
  /** Its middle, in pixels from the middle of the section and from its top. */
  x: number;
  y: number;
  size: number;
  tilt: number;
  /** An app further away than the rest: fainter, and slower to drift. */
  isFar?: boolean;
  /** Only where the page is wide enough to have room out there. */
  isOuter?: boolean;
}

interface ScatterProps {
  items: readonly Scattered[];
  /** Where these GAIAs start in the visit's order of skins, so no two on the page match. */
  firstSkin?: number;
}

/** GAIAs and apps around a headline, placed by hand. Left out where there is no margin. */
export function Scatter({ items, firstSkin = 0 }: Readonly<ScatterProps>) {
  let gaias = 0;
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 hidden xl:block">
      {items.map(({ app, friend, x, y, size, tilt, isFar, isOuter }, index) => (
        <div
          key={`${x},${y}`}
          className={cn(
            "absolute animate-home-float motion-reduce:animate-none",
            isOuter && "hidden 2xl:block",
          )}
          style={{
            top: y - size / 2,
            left: `calc(50% + ${x - size / 2}px)`,
            width: size,
            height: size,
            animationDelay: `${index * -1.7}s`,
            animationDuration: isFar ? "11s" : undefined,
          }}
        >
          <div style={{ rotate: `${tilt}deg` }}>
            {app && (
              <div
                className="pointer-events-auto animate-pop-in motion-reduce:animate-none"
                style={{ animationDelay: `${(index % 7) * 60}ms` }}
              >
                <AppIcon app={app} size={size} isFar={isFar} />
              </div>
            )}
            {friend && <FriendGaia friend={friend} size={size} />}
            {!app && !friend && (
              <GaiaOrb turn={firstSkin + gaias++} size={size} />
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
