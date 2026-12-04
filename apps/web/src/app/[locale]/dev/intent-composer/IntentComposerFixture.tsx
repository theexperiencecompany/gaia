"use client";

import { useCallback, useRef } from "react";

import FollowUpActions from "@/features/chat/components/bubbles/bot/FollowUpActions";
import Composer from "@/features/chat/components/composer/Composer";

const USER_TEXT =
  "need flights to Bangalore for the pitch tomorrow, cheapest one before 10";

const BOT_TEXT =
  "Found one. The 5am Akasa flight lands at 7:10, and it's the cheapest at ₹5,312. I've filled in both your details — you just need to pay 👇";

export default function IntentComposerFixture({
  conversation,
}: {
  conversation: boolean;
}) {
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const noop = useCallback(() => undefined, []);

  return (
    <div
      className="flex h-screen w-full justify-center bg-[#0f1014] text-zinc-100"
      data-testid="intent-composer-fixture"
    >
      <div className="mx-auto flex h-full w-full max-w-5xl flex-col px-6 pt-8 pb-10">
        <div
          className={`flex flex-1 flex-col gap-4 ${
            conversation ? "justify-end pb-6" : "justify-center"
          }`}
        >
          {conversation ? (
            <div className="mx-auto flex w-full max-w-3xl flex-col gap-4">
              <div className="flex justify-end">
                <div className="max-w-lg rounded-3xl rounded-br-lg bg-zinc-800 px-4 py-3 text-sm font-light text-zinc-100">
                  {USER_TEXT}
                </div>
              </div>
              <div className="flex items-start gap-3">
                <div className="mt-1 size-8 shrink-0 rounded-full bg-gradient-to-br from-zinc-700 to-zinc-900" />
                <div className="max-w-xl rounded-3xl rounded-bl-lg border border-white/10 bg-zinc-900 px-4 py-3 text-sm font-light text-zinc-200">
                  {BOT_TEXT}
                </div>
              </div>
              <div className="pl-11">
                <FollowUpActions
                  actions={[
                    "Book a hotel",
                    "Find a rental car",
                    "Add to calendar",
                  ]}
                  loading={false}
                />
              </div>
            </div>
          ) : null}
        </div>

        <div className="mt-6 shrink-0">
          <Composer
            hasMessages={conversation}
            inputRef={inputRef}
            scrollToBottom={noop}
            voiceModeActive={noop}
          />
        </div>
      </div>
    </div>
  );
}
