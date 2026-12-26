"use client";

import { useRef } from "react";
import { AppPicker } from "@/features/landing/components/home/chat/AppPicker";
import { AppSwitcher } from "@/features/landing/components/home/chat/AppSwitcher";
import { DoneList } from "@/features/landing/components/home/chat/DoneList";
import { StoryPhone } from "@/features/landing/components/home/chat/StoryPhone";
import { useStories } from "@/features/landing/components/home/chat/useStories";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";

/** The app you text from, the few texts, and beside them everything GAIA got done for those. */
export function PhoneStage() {
  const stageRef = useRef<HTMLDivElement>(null);
  const progress = useStories(stageRef);

  return (
    <>
      <HomeHeading title="One assistant, everywhere you text">
        It&apos;s the same GAIA in every app, and it remembers you in all of
        them.
      </HomeHeading>
      <div
        ref={stageRef}
        className="mx-auto mt-12 grid max-w-6xl items-center gap-x-14 gap-y-8 xl:grid-cols-[1fr_auto_1fr]"
      >
        <div className="max-xl:hidden">
          <AppPicker progress={progress} />
        </div>
        <div className="mx-auto w-[340px] max-w-full">
          <div className="mb-3 xl:hidden">
            <AppSwitcher progress={progress} />
          </div>
          {/* 390 by 815, a real phone's shape, a little smaller. */}
          <div className="[zoom:0.87]">
            <StoryPhone progress={progress} />
          </div>
        </div>
        <div className="max-xl:mx-auto max-xl:w-full max-xl:max-w-sm">
          <DoneList progress={progress} />
        </div>
      </div>
    </>
  );
}
