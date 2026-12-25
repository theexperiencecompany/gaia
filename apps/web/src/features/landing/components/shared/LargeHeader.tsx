import { Chip } from "@heroui/react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import { SoftBlurInBlock, TextSoftBlurIn } from "./TextSoftBlurIn";

export default function LargeHeader({
  chipText,
  headingText,
  subHeadingText,
  chipText2,
  centered = false,
}: Readonly<{
  chipText?: ReactNode;
  chipText2?: ReactNode;
  headingText: ReactNode;
  subHeadingText?: ReactNode;
  centered?: boolean;
}>) {
  const headingClass = cn(
    "title-section relative z-2 my-2 sm:text-5xl",
    centered ? "text-center" : "text-left",
  );

  return (
    <div
      className={`flex max-w-(--breakpoint-xl) flex-col ${centered ? "items-center text-center" : "items-start text-left"}`}
    >
      <div
        className={`flex w-full gap-1 ${centered ? "items-center justify-center" : "items-start justify-start"}`}
      >
        {chipText && (
          <div className="mb-2 text-[15px] font-medium text-ink-muted">
            {chipText}
          </div>
        )}

        {chipText2 && (
          <Chip variant="soft" color="danger">
            {chipText2}
          </Chip>
        )}
      </div>

      {typeof headingText === "string" ? (
        <TextSoftBlurIn text={headingText} as="h2" className={headingClass} />
      ) : (
        <SoftBlurInBlock as="h2" className={headingClass}>
          {headingText}
        </SoftBlurInBlock>
      )}

      {!!subHeadingText && (
        <SoftBlurInBlock
          className={cn(
            "max-w-(--breakpoint-md) text-base text-ink-muted sm:text-xl",
            centered && "text-center",
          )}
        >
          {subHeadingText}
        </SoftBlurInBlock>
      )}
    </div>
  );
}
