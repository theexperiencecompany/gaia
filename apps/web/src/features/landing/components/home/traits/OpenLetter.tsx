"use client";

import Image from "next/image";
import type { ReactNode } from "react";
import { LetterModal } from "@/components/shared/LetterModal";
import { BRIEF_LETTER_WIDTH } from "@/features/briefing/letterTokens";
import { letterImage } from "@/features/landing/components/home/traits/letterImage";
import {
  COVER_IMAGE,
  type Letter,
} from "@/features/landing/components/home/traits/letters";

interface OpenLetterProps {
  letter: Letter;
  isOpen: boolean;
  onClose: () => void;
  /** Sits beside the close button. */
  actions: ReactNode;
}

/** One morning's letter, whole, to be read. Its cover from the pile shows until the rest has loaded. */
export function OpenLetter({
  letter,
  isOpen,
  onClose,
  actions,
}: Readonly<OpenLetterProps>) {
  const { alt, ...image } = letterImage(letter).props;
  return (
    <LetterModal
      isOpen={isOpen}
      onClose={onClose}
      ariaLabel={`A morning letter, ${letter.name} design`}
      actions={actions}
    >
      <div
        key={letter.src}
        className="relative animate-in transition-none duration-300 fade-in"
        style={{ width: BRIEF_LETTER_WIDTH }}
      >
        <Image
          {...COVER_IMAGE}
          src={letter.cover}
          alt=""
          className="absolute inset-x-0 top-0 h-auto w-full"
        />
        {/* biome-ignore lint/performance/noImgElement: next/image's own props, shared with the preload */}
        <img {...image} alt={alt} className="relative h-auto w-full" />
      </div>
    </LetterModal>
  );
}
