import { GaiaOrb } from "@/features/landing/components/home/gaias/GaiaOrb";

export interface Scattered {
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

/** GAIAs around a headline, placed by hand. Left out where there is no margin. */
export function Scatter({ items, firstSkin }: Readonly<ScatterProps>) {
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 hidden xl:block">
      {items.map(({ x, y, size, tilt }, index) => (
        <div
          key={`${x},${y}`}
          className="absolute animate-home-float motion-reduce:animate-none"
          style={{
            top: y - size / 2,
            left: `calc(50% + ${x - size / 2}px)`,
            width: size,
            height: size,
            animationDelay: `${index * -1.7}s`,
          }}
        >
          <div style={{ rotate: `${tilt}deg` }}>
            <GaiaOrb turn={firstSkin + index} size={size} />
          </div>
        </div>
      ))}
    </div>
  );
}
