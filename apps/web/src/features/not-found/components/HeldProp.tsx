import { useReducedMotion } from "motion/react";
import Image from "next/image";
import { Press } from "@/components/card-kit/press";
import { BALL, BOARD, PROP_SCALE } from "@/features/not-found/config/stage";

interface PressableProps {
  scale: number;
  /** Its size and middle from the ball's middle, on a ball of 400. */
  width: number;
  height: number;
  y: number;
  label: string;
  onPress: () => void;
}

interface PropProps extends PressableProps {
  src: string;
}

/** Something standing in front of GAIA, which stays where it is when GAIA is thrown. */
export function StandingProp({
  scale,
  src,
  width,
  height,
  y,
  label,
  onPress,
}: Readonly<PropProps>) {
  const unit = scale * PROP_SCALE;
  return (
    <Press
      aria-label={label}
      onPress={onPress}
      className="absolute left-1/2 z-20 -translate-1/2 cursor-pointer rounded-lg outline-accent transition-transform duration-150 ease-out active:scale-[.97] motion-reduce:transition-none"
      style={{
        width: width * unit,
        height: height * unit,
        top: `calc(50% + ${(BALL.y - BOARD.height / 2) * scale + y * unit}px)`,
      }}
    >
      <Image
        src={src}
        alt=""
        width={width}
        height={height}
        unoptimized
        draggable={false}
        className="size-full"
      />
    </Press>
  );
}

/** Where what GAIA holds can be pressed. GAIA draws it itself, and can be picked up by it. */
export function HeldArea({
  scale,
  src,
  width,
  height,
  y,
  label,
  onPress,
}: Readonly<PropProps>) {
  const unit = scale * PROP_SCALE;
  // Asked for less motion, GAIA is a picture, so what it holds is one too.
  const isCalm = useReducedMotion() ?? false;
  return (
    <Press
      aria-label={label}
      onPress={onPress}
      className="absolute left-1/2 -translate-1/2 cursor-pointer rounded-lg outline-accent"
      style={{
        width: width * unit,
        height: height * unit,
        top: `calc(50% + ${y * unit}px)`,
      }}
    >
      {isCalm && (
        <Image
          src={src}
          alt=""
          width={width}
          height={height}
          unoptimized
          draggable={false}
          className="size-full object-contain"
        />
      )}
    </Press>
  );
}
