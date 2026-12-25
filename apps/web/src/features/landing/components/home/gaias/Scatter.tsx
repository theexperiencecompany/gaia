import Image from "next/image";
import { GaiaOrb } from "@/features/landing/components/home/gaias/GaiaOrb";

export interface Scattered {
  /** An app's icon; without one it is a GAIA. */
  icon?: string;
  /** Its middle, in pixels from the middle of the section and from its top. */
  x: number;
  y: number;
  size: number;
  tilt: number;
}

interface ScatterProps {
  items: readonly Scattered[];
  /** Where these GAIAs start in the visit's order of skins, so no two on the page match. */
  firstSkin: number;
}

/** The share of a Mac icon's picture that the icon itself fills. */
const ICON_SHARE = 206 / 256;

/** GAIAs and apps around a headline, placed by hand. Left out where there is no margin. */
export function Scatter({ items, firstSkin }: Readonly<ScatterProps>) {
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 hidden xl:block">
      {items.map(({ icon, x, y, size, tilt }, index) => (
        <div
          key={`${x},${y}`}
          className="absolute animate-[home-float_7s_ease-in-out_infinite_alternate] motion-reduce:animate-none"
          style={{
            top: y - size / 2,
            left: `calc(50% + ${x - size / 2}px)`,
            width: size,
            height: size,
            animationDelay: `${index * -1.7}s`,
          }}
        >
          <div style={{ rotate: `${tilt}deg` }}>
            {icon ? (
              <Image
                src={icon}
                alt=""
                width={256}
                height={256}
                draggable={false}
                className="max-w-none"
                style={{
                  width: size / ICON_SHARE,
                  height: size / ICON_SHARE,
                  translate: `${(size - size / ICON_SHARE) / 2}px ${(size - size / ICON_SHARE) / 2}px`,
                }}
              />
            ) : (
              <GaiaOrb turn={firstSkin + index} size={size} />
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
