import {
  type Friend,
  FriendGaia,
} from "@/features/landing/components/home/gaias/FriendGaia";

export interface Scattered {
  friend: Friend;
  /** Its middle, in pixels from the middle of the section and from its top. */
  x: number;
  y: number;
  size: number;
  tilt: number;
}

/** Friends around a headline, placed by hand. Left out where there is no margin. */
export function Scatter({ items }: Readonly<{ items: readonly Scattered[] }>) {
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 hidden xl:block">
      {items.map(({ friend, x, y, size, tilt }, index) => (
        <div
          key={friend}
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
            <FriendGaia friend={friend} size={size} />
          </div>
        </div>
      ))}
    </div>
  );
}
