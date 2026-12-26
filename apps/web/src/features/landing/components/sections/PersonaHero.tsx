import { Chip } from "@heroui/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { PageGaia } from "@/components/shared/PageGaia";
import type { PagePose } from "@/config/livingPoses";
import GetStartedButton from "../shared/GetStartedButton";

const ease = [0.22, 1, 0.36, 1] as const;

interface PersonaHeroProps {
  readonly pose: PagePose;
  /** Who the page is for, on the chip above the title. */
  readonly audience: string;
  readonly title: string;
  readonly titleSecondLine: string;
  /** The paragraph under the title. */
  readonly children: ReactNode;
}

/** The opening of every "for <persona>" page. */
export function PersonaHero({
  pose,
  audience,
  title,
  titleSecondLine,
  children,
}: PersonaHeroProps) {
  return (
    <section className="flex flex-col items-center px-6 pt-36 pb-16 text-center">
      <PageGaia pose={pose} />
      <m.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5, ease }}
        className="mb-6"
      >
        <Chip variant="soft" color="accent" size="md">
          {audience}
        </Chip>
      </m.div>
      <m.h1
        initial={{ opacity: 0, y: 24 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.7, ease, delay: 0.1 }}
        className="title-page mb-6 max-w-5xl"
      >
        {title}
        <br />
        {titleSecondLine}
      </m.h1>
      <m.p
        initial={{ opacity: 0, y: 24 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.7, ease, delay: 0.2 }}
        className="mb-10 max-w-2xl text-balance text-xl leading-relaxed text-ink-muted"
      >
        {children}
      </m.p>
      <m.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.7, ease, delay: 0.3 }}
      >
        <GetStartedButton text="See it in action" size="lg" />
      </m.div>
    </section>
  );
}
