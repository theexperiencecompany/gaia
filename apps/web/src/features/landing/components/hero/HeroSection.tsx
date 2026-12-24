import { CircleArrowRight02Icon } from "@icons";
import Image from "next/image";
import { SiteLink } from "@/components/seo/SiteLink";
import type { LatestRelease } from "@/features/landing/utils/getLatestRelease";
import GetStartedButton from "../shared/GetStartedButton";
import { SoftBlurInBlock, TextSoftBlurIn } from "../shared/TextSoftBlurIn";

export default function HeroSection({
  isDark = false,
  latestRelease,
}: Readonly<{
  isDark?: boolean;
  latestRelease?: LatestRelease | null;
}>) {
  return (
    <div className="relative w-full flex-col gap-8 pt-32 pb-20 sm:pt-44 sm:pb-30">
      {/* Above-the-fold: blur-in is CSS-driven (see TextSoftBlurIn/SoftBlurInBlock
          `immediate`), so the hero paints and animates straight from SSR HTML
          without waiting for React hydration. A plain layout div replaces the old
          Framer-Motion MotionContainer, which gated visibility on hydration and
          double-blurred the heading. */}
      <div className="relative z-2 flex h-full flex-col items-center justify-start gap-4 bg-transparent">
        {latestRelease && (
          <SoftBlurInBlock
            immediate
            delay={0}
            duration={0.5}
            className="mx-auto mb-2 flex w-full justify-center"
          >
            <SiteLink
              href="https://docs.heygaia.io/release-notes"
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex items-center gap-2 text-[13px] hover:bg-white/20 rounded-full px-1 py-1 transition hover:scale-105"
            >
              <span
                className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold uppercase tracking-[0.12em] ${
                  isDark ? "bg-white text-black" : "bg-black text-white"
                }`}
              >
                New
              </span>
              <span
                className={`max-w-[42ch] truncate ${
                  isDark ? "text-zinc-50" : "text-zinc-800"
                }`}
              >
                {latestRelease.headline}
              </span>
            </SiteLink>
          </SoftBlurInBlock>
        )}

        <h1
          aria-label="Get a workday back every week"
          className="max-w-(--breakpoint-2xl) text-center text-[3.2rem] leading-none sm:text-[5.75rem] font-semibold overflow-visible font-serif cursor-default select-none"
        >
          <TextSoftBlurIn
            text="Get a workday back"
            as="span"
            immediate
            charStagger={0.04}
            className="block"
            gradient={
              isDark
                ? "linear-gradient(to bottom, #ffffff, #dbdbdb)"
                : "linear-gradient(to bottom, #837e88, #000000)"
            }
          />
          <TextSoftBlurIn
            text="every week"
            as="span"
            immediate
            startDelay={0.4}
            charStagger={0.04}
            className="block"
            gradient={
              isDark
                ? "linear-gradient(to bottom, #ffffff, #dbdbdb)"
                : "linear-gradient(to bottom, #837e88, #000000)"
            }
          />
        </h1>
      </div>

      {/* Subtitle + CTA rendered outside MotionContainer to avoid stagger delay (LCP fix) */}
      <div className="relative z-2 mt-8 flex flex-col items-center gap-4 bg-transparent sm:mt-10">
        <SoftBlurInBlock immediate delay={0.35} className="relative">
          <div
            className={`mb-3 max-w-(--breakpoint-lg) items-center justify-center gap-x-1.5 gap-y-1 px-4 py-0 text-center text-lg leading-7 sm:px-0 sm:text-xl ${isDark ? "text-zinc-200" : "text-black"}`}
          >
            <span>
              GAIA watches your inbox, calendar, and tools and acts before you
              ask.
            </span>
            <br />
            <div className="inline-flex flex-wrap items-center justify-center gap-y-1 align-middle">
              <span>Text it on</span>
              <SiteLink href={"/bots"}>
                <Image
                  src="/images/icons/macos/whatsapp.webp"
                  alt="WhatsApp logo"
                  className="inline-block size-7 rotate-12 hover:scale-105 transition-transform ml-2"
                  width={28}
                  height={28}
                  loading="eager"
                />
                <Image
                  src="/images/icons/macos/slack.webp"
                  alt="Slack logo"
                  className="inline-block size-7 -rotate-12 hover:scale-105 transition-transform"
                  width={28}
                  height={28}
                  loading="eager"
                />
                <Image
                  src="/images/icons/macos/discord.webp"
                  alt="Discord logo"
                  className="inline-block size-7 rotate-12 hover:scale-105 transition-transform"
                  width={28}
                  height={28}
                  loading="eager"
                />
                <Image
                  src="/images/icons/macos/telegram.webp"
                  alt="Telegram logo"
                  className="inline-block size-7 -rotate-12 hover:scale-105 transition-transform mr-1"
                  width={28}
                  height={28}
                  loading="eager"
                />
              </SiteLink>
              <span>or use the web app.</span>
            </div>
          </div>
        </SoftBlurInBlock>
        <div className="mt-4 flex gap-8">
          <SoftBlurInBlock immediate delay={0.55}>
            <GetStartedButton
              btnColor={isDark ? "#00bbff" : "#000000"}
              classname="px-1 hover:scale-105"
              text={
                <div className="flex items-center gap-1.5">
                  Sign Up <CircleArrowRight02Icon width={20} height={20} />
                </div>
              }
            />
          </SoftBlurInBlock>
        </div>
      </div>
    </div>
  );
}
