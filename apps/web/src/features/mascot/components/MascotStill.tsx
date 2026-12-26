import { composeLook } from "@shared/mascot/composeLook";
import { composeStill } from "@shared/mascot/composeStill";
import { stillBoxes } from "@shared/mascot/figure";
import type { BadgeText } from "@shared/mascot/nameBadge";
import type { MascotLook } from "@shared/mascot/options";
import { MASCOT_SKINS } from "@shared/mascot/skinCatalog";
import Image from "next/image";
import type { CSSProperties } from "react";
import { artUrl } from "@/features/mascot/config/art";

type Box = ReturnType<typeof stillBoxes>["layer"];

interface MascotStillProps {
  look: MascotLook;
  /** The ball's width in pixels; a hat or wings reach past it without taking room. */
  size: number;
  /** On screen when the page opens, so its pictures are fetched ahead of the rest. */
  isFirst?: boolean;
  /** Lazy for one of a crowd, which a phone may never show. */
  loading?: "eager" | "lazy";
}

/** A part of the face: its picture is a shape, filled with one colour. */
function FacePart({
  url,
  tint,
  box: { left, top, width, height },
}: Readonly<{ url: string; tint: string; box: Box }>) {
  return (
    <div
      className="absolute bg-picked [mask:var(--shape)_center/contain_no-repeat]"
      style={
        {
          left,
          top,
          width,
          height,
          "--picked": tint,
          "--shape": `url("${url}")`,
        } as CSSProperties
      }
    />
  );
}

/** The name on a badge, written where the animated one has it. */
function BadgeName({
  badge: { text, size, x, y, degrees, colour },
  box,
}: Readonly<{ badge: BadgeText; box: Box }>) {
  return (
    <span
      className="absolute -translate-1/2 rotate-(--turn) whitespace-nowrap font-extrabold text-(--ink) text-(length:--size) leading-none"
      style={
        {
          left: box.left + x * box.width,
          top: box.top + y * box.width,
          "--ink": colour,
          "--size": `${size * box.width}px`,
          "--turn": `${degrees}deg`,
        } as CSSProperties
      }
    >
      {text}
    </span>
  );
}

/** GAIA standing still: a few pictures on top of each other. */
export function MascotStill({
  look,
  size,
  isFirst = false,
  loading = "eager",
}: Readonly<MascotStillProps>) {
  const boxes = stillBoxes(size, MASCOT_SKINS[look.skin].size);
  const { badge } = composeLook(look);
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0">
      {composeStill(look).map(({ path, box, tint }) => {
        const { left, top, width, height } = boxes[box];
        return tint ? (
          <FacePart
            key={path}
            url={artUrl(path)}
            tint={tint}
            box={boxes[box]}
          />
        ) : (
          <Image
            key={path}
            src={artUrl(path)}
            alt=""
            width={Math.round(width)}
            height={Math.round(height)}
            unoptimized
            loading={loading}
            // The homepage picks one of a crowd its look before React arrives.
            suppressHydrationWarning={loading === "lazy"}
            fetchPriority={isFirst ? "high" : "auto"}
            draggable={false}
            className="absolute max-w-none"
            style={{ left, top, width, height }}
          />
        );
      })}
      {badge && <BadgeName badge={badge} box={boxes.layer} />}
    </div>
  );
}
