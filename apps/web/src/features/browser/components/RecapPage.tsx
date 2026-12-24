"use client";

import { Skeleton } from "@heroui/react";
import { AiWebBrowsingIcon } from "@icons";
import { ApiError } from "@shared/api";
import { RecapSlideshow } from "@shared/cards/RecapSlideshow";
import { surfaceVariants } from "@shared/cards/surface";
import { useQuery } from "@tanstack/react-query";
import Image from "next/image";
import { useMemo } from "react";
import SearchedImageDialog from "@/features/chat/components/bubbles/bot/SearchedImageDialog";
import { browserApi } from "../api/browserApi";

const HTTP_NOT_FOUND = 404;

const isExpired = (error: Error): boolean =>
  error instanceof ApiError && error.status === HTTP_NOT_FOUND;

/**
 * The recap a chat app's link opens: every step the run photographed, with
 * the caption GAIA wrote for it. The code in the link is the authority, so
 * there is no web session and no app chrome, like the live view.
 */
export function RecapPage({ code }: Readonly<{ code: string }>) {
  const recap = useQuery({
    queryKey: ["browser-recap", code],
    queryFn: () => browserApi.getRecap(code),
    retry: false,
  });
  const shots = useMemo(
    () =>
      (recap.data?.frames ?? []).map((frame, i) => ({
        index: i + 1,
        url: frame.url,
        caption: frame.caption,
      })),
    [recap.data],
  );
  // Only a code the API no longer knows is "gone"; any other failure is a real error.
  if (recap.isError && !isExpired(recap.error)) throw recap.error;
  // A refetch that finds the code gone keeps the last frames in the query, so check it first.
  const isGone = recap.isError;

  return (
    <div className="flex min-h-dvh flex-col bg-sunken text-ink">
      <header className="flex items-center gap-3 px-4 py-3">
        <Image
          src="/brand/gaia_wordmark_white.png"
          alt="GAIA"
          width={82}
          height={24}
          priority
          className="h-6 w-auto"
        />
        <span className="text-sm text-ink-faint">Browser recap</span>
      </header>
      <main className="flex flex-1 items-start justify-center px-3.5 pb-6">
        <div
          className={surfaceVariants({
            tone: "raised",
            className: "w-full max-w-4xl",
          })}
        >
          {recap.isPending ? (
            <Skeleton className="aspect-[16/10] w-full rounded-2xl" />
          ) : shots.length > 0 && !isGone ? (
            <RecapSlideshow shots={shots} enableKeyboard />
          ) : (
            <div
              className={surfaceVariants({
                tone: "inset",
                pad: "none",
                className:
                  "flex flex-col items-center gap-2 px-6 py-16 text-center",
              })}
            >
              <AiWebBrowsingIcon className="size-6 text-ink-faint" />
              <p className="text-sm font-medium text-ink">
                This recap is no longer available
              </p>
              <p className="text-sm text-ink-faint">
                Recaps open for a week after the task ends.
              </p>
            </div>
          )}
        </div>
      </main>
      {!isGone && <SearchedImageDialog />}
    </div>
  );
}
