"use client";

import { ShuffleIcon } from "@icons";
import { AnimatePresence, type TargetAndTransition } from "motion/react";
import * as m from "motion/react-m";
import Image from "next/image";
import { useRef, useState } from "react";
import { preload } from "react-dom";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LETTER_CONTROL_PROPS } from "@/components/shared/letterControlProps";
import { letterImage } from "@/features/landing/components/home/traits/letterImage";
import {
  COVER_IMAGE,
  LETTERS,
  type Letter,
} from "@/features/landing/components/home/traits/letters";
import { useExamples } from "@/features/landing/components/home/useExamples";
import { clientLazy } from "@/lib/clientLazy";

const loadOpenLetter = () =>
  import("@/features/landing/components/home/traits/OpenLetter").then(
    (file) => ({ default: file.OpenLetter }),
  );
const OpenLetter = clientLazy(loadOpenLetter);

/** Starts loading a letter and its reader on the way to the click, so it opens ready. */
function getReady(letter: Letter) {
  const { props } = letterImage(letter);
  preload(props.src, {
    as: "image",
    imageSrcSet: props.srcSet,
    imageSizes: props.sizes,
  });
  void loadOpenLetter();
}

const SETTLE = {
  duration: 0.55,
  ease: [0.22, 1, 0.36, 1],
  zIndex: { duration: 0 },
} as const;
const FRONT: TargetAndTransition = {
  opacity: 1,
  x: 0,
  y: 0,
  rotate: -3,
  zIndex: 2,
};
const BEHIND: TargetAndTransition = {
  opacity: 1,
  x: 26,
  y: 12,
  rotate: 5,
  zIndex: 1,
};
/** Off the top of the pile. */
const AWAY: TargetAndTransition = {
  opacity: 0,
  x: -110,
  y: 30,
  rotate: -14,
  zIndex: 3,
};

/** A pile of morning letters, each in another design: open the top one, or shuffle on to the next. */
export function MorningBrief() {
  const ref = useRef<HTMLDivElement>(null);
  /** Null until the first time one is opened, which is when the reader is fetched. */
  const [isOpen, setIsOpen] = useState<boolean | null>(null);
  const {
    example: letter,
    index,
    next,
    hold,
  } = useExamples(ref, LETTERS, {
    restMs: 4600,
    firstMs: 700,
    isPaused: isOpen === true,
  });
  const under = LETTERS[(index + 1) % LETTERS.length];
  /** Out of sight under the pile, so that it has loaded by the time it shows. */
  const upcoming = LETTERS[(index + 2) % LETTERS.length];
  const shuffle = (
    <GaiaButton
      {...LETTER_CONTROL_PROPS}
      isIconOnly
      aria-label="Another design"
      onPress={next}
    >
      <ShuffleIcon className="size-5" />
    </GaiaButton>
  );

  return (
    <div ref={ref} className="relative mt-8 flex-1" {...hold}>
      <AnimatePresence initial={false}>
        {[under, letter].map((shown) => (
          <m.button
            key={shown.src}
            type="button"
            aria-label={`Open the letter, ${shown.name} design`}
            aria-hidden={shown !== letter}
            tabIndex={shown === letter ? 0 : -1}
            className="absolute top-0 left-[13%] w-[68%] cursor-pointer outline-accent"
            initial={{ ...BEHIND, opacity: 0, y: 60 }}
            animate={shown === letter ? FRONT : BEHIND}
            exit={AWAY}
            transition={SETTLE}
            onPointerEnter={() => getReady(shown)}
            onFocus={() => getReady(shown)}
            onClick={() => setIsOpen(true)}
          >
            <Image
              {...COVER_IMAGE}
              src={shown.cover}
              alt=""
              className="h-auto w-full shadow-object"
            />
          </m.button>
        ))}
      </AnimatePresence>
      <Image
        {...COVER_IMAGE}
        key={upcoming.src}
        src={upcoming.cover}
        alt=""
        className="pointer-events-none absolute top-0 left-[13%] h-auto w-[68%] opacity-0"
      />
      <div className="absolute right-5 bottom-5 z-10">{shuffle}</div>
      {isOpen !== null && (
        <OpenLetter
          letter={letter}
          isOpen={isOpen}
          onClose={() => setIsOpen(false)}
          actions={shuffle}
        />
      )}
    </div>
  );
}
