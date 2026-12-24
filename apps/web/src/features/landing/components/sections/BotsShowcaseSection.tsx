"use client";

import { Chip } from "@heroui/react";
import {
  ArrowLeft02Icon,
  ArrowRight02Icon,
  CircleArrowRight02Icon,
} from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import Image from "next/image";
import { useCallback, useEffect, useRef, useState } from "react";
import { SiteLink } from "@/components/seo/SiteLink";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { RaisedButton } from "@/components/ui/raised-button";
import { BOT_LINKS } from "@/features/bots/constants";
import { useBotLinks } from "@/features/bots/hooks/useBotLinks";
import {
  ChatDemo,
  type ChatMessageItem,
  type ChatPlatform,
} from "../iphone/ChatDemo";
import { IPhoneMockup } from "../iphone/IPhoneMockup";
import {
  cascadeDurationMs,
  useStaggeredMessages as useStaggeredMessagesShared,
} from "../iphone/useStaggeredMessages";
import { InViewMount } from "../shared/InViewMount";
import LargeHeader from "../shared/LargeHeader";

interface ActionLink {
  label: string;
  href: string;
  external?: boolean;
}

interface PhoneConfig {
  screenBackground?: string;
  statusBarTone?: "auto" | "light" | "dark";
}

interface DemoConfig {
  title?: string;
  subtitle?: string;
  messages: ChatMessageItem[];
}

interface Platform {
  id: ChatPlatform;
  name: string;
  icon: string;
  primaryAction: ActionLink;
  phone: PhoneConfig;
  demo: DemoConfig;
}

const AVATAR_ARYAN = "/aryan-avatar.webp";

const PLATFORMS: Platform[] = [
  {
    id: "whatsapp",
    name: "WhatsApp",
    icon: "/images/icons/macos/whatsapp.webp",
    primaryAction: {
      label: "Message on WhatsApp",
      href: BOT_LINKS.whatsapp,
      external: true,
    },
    phone: { screenBackground: "#F6F6F6" },
    demo: {
      title: "GAIA",
      messages: [
        {
          from: "them",
          text: "morning ☀️ you've got 4 back to back from 9.30, plus that investor draft you flagged yesterday",
          time: "9:02",
        },
        {
          from: "them",
          text: "want me to push standup to 11 so you have a coffee window?",
          time: "9:02",
        },
        {
          from: "me",
          text: "yes pls. also remind me to call mom at 8 🙏",
          time: "9:04",
          status: "read",
        },
        {
          from: "them",
          text: "done & done 🫡",
          time: "9:04",
        },
      ],
    },
  },
  {
    id: "telegram",
    name: "Telegram",
    icon: "/images/icons/macos/telegram.webp",
    primaryAction: {
      label: "Message on Telegram",
      href: BOT_LINKS.telegram,
      external: true,
    },
    phone: { screenBackground: "#F6F6F6" },
    demo: {
      title: "GAIA",
      subtitle: "bot",
      messages: [
        {
          from: "them",
          text: "heads up: 12 unread since last night. only 3 actually need you, the rest is noise",
          time: "14:02",
        },
        {
          from: "them",
          text: "already drafted replies to the linear founder + the recruiter, they're waiting on your ok",
          time: "14:02",
        },
        {
          from: "me",
          text: "perfect. also book me to NYC next thursday",
          time: "14:04",
          status: "read",
        },
        {
          from: "them",
          text: "delta has $189 out at 8am, lands 11ish. holding the fare, say the word and I'll book it ✈️",
          time: "14:05",
        },
      ],
    },
  },
  {
    id: "slack",
    name: "Slack",
    icon: "/images/icons/macos/slack.webp",
    primaryAction: {
      label: "Install in Slack",
      href: BOT_LINKS.slack,
    },
    phone: {},
    demo: {
      title: "design",
      subtitle: "42 members",
      messages: [
        {
          author: "GAIA",
          text: "standup draft for design is ready, pulled from 4 open PRs and 6 figma comments overnight 🧵",
          time: "10:24 AM",
          reactions: [
            { emoji: "🎉", count: 4 },
            { emoji: "🔥", count: 2 },
          ],
        },
        {
          author: "Aryan",
          avatar: AVATAR_ARYAN,
          text: "send it. also draft a reply to the PM thread in #product",
          time: "10:25 AM",
        },
        {
          author: "GAIA",
          text: "posted. PM reply drafted, DMing it to you in 30s",
          time: "10:26 AM",
        },
      ],
    },
  },
  {
    id: "discord",
    name: "Discord",
    icon: "/images/icons/macos/discord.webp",
    primaryAction: {
      label: "Add to Your Server",
      href: BOT_LINKS.discord,
      external: true,
    },
    phone: { screenBackground: "#1E1F22", statusBarTone: "light" },
    demo: {
      title: "general",
      messages: [
        {
          author: "GAIA",
          authorColor: "#9CC3FF",
          text: "weekly ship digest is in: 12 PRs merged, 4 features shipped, 2 incidents resolved 🚀",
          time: "9:14 PM",
          reactions: [{ emoji: "👍", count: 3 }],
        },
        {
          author: "Aryan",
          avatar: AVATAR_ARYAN,
          authorColor: "#F47FFF",
          text: "post it in #releases",
          time: "9:15 PM",
        },
        {
          author: "GAIA",
          authorColor: "#9CC3FF",
          text: "posted, ping me if anyone has follow-ups",
          time: "9:15 PM",
        },
      ],
    },
  },
  {
    id: "imessage",
    name: "iMessage",
    icon: "/images/icons/macos/imessage.webp",
    primaryAction: {
      label: "Connect Your Number",
      href: BOT_LINKS.imessage,
    },
    phone: { screenBackground: "#FFFFFF" },
    demo: {
      title: "GAIA",
      messages: [
        {
          from: "them",
          text: "your 3pm clashes with the dentist. moved it to tomorrow, same time, invite updated",
        },
        {
          from: "me",
          text: "lifesaver. add a note to call sarah before it",
          time: "3:04 PM",
          status: "read",
        },
        {
          from: "them",
          text: "added. anything else?",
        },
      ],
    },
  },
];

function BotsShowcaseDemo() {
  const [activeId, setActiveId] = useState<ChatPlatform>(PLATFORMS[0].id);
  const [userPaused, setUserPaused] = useState(false);
  const active = PLATFORMS.find((p) => p.id === activeId) ?? PLATFORMS[0];
  const botLinks = useBotLinks();
  const activeAction = {
    ...active.primaryAction,
    href: botLinks?.[active.id] ?? active.primaryAction.href,
  };

  const sectionRef = useRef<HTMLDivElement>(null);
  const inView = useSectionInView(sectionRef, 0.25);

  const visibleMessages = useStaggeredMessagesShared(
    active.demo.messages,
    inView,
  );
  const phoneRef = useRef<HTMLDivElement>(null);
  const isCtaFloating = useFloatingCta(phoneRef);

  // Auto-rotate resumes whenever the section is out of view; while in view it
  // respects the user's pause toggle (set by any manual navigation action).
  const autoRotate = !inView || !userPaused;

  const handleSelect = useCallback((id: ChatPlatform) => {
    setActiveId(id);
    setUserPaused(true);
  }, []);

  const handlePrev = useCallback(() => {
    setUserPaused(true);
    setActiveId((current) => {
      const idx = PLATFORMS.findIndex((p) => p.id === current);
      return PLATFORMS[(idx - 1 + PLATFORMS.length) % PLATFORMS.length].id;
    });
  }, []);

  const handleNext = useCallback(() => {
    setUserPaused(true);
    setActiveId((current) => {
      const idx = PLATFORMS.findIndex((p) => p.id === current);
      return PLATFORMS[(idx + 1) % PLATFORMS.length].id;
    });
  }, []);

  useEffect(() => {
    if (!inView || !autoRotate) return;
    const cascadeMs = cascadeDurationMs(active.demo.messages.length);
    const dwellMs = 2500;
    const id = window.setTimeout(() => {
      setActiveId((current) => {
        const idx = PLATFORMS.findIndex((p) => p.id === current);
        return PLATFORMS[(idx + 1) % PLATFORMS.length].id;
      });
    }, cascadeMs + dwellMs);
    return () => window.clearTimeout(id);
  }, [inView, autoRotate, active]);

  return (
    <div ref={sectionRef} className="flex w-full flex-col items-center gap-8">
      <PlatformChips
        platforms={PLATFORMS}
        activeId={activeId}
        onSelect={handleSelect}
      />

      <div ref={phoneRef}>
        <PhoneFrame platform={active} messages={visibleMessages} />
      </div>

      <FloatingCTA
        isFloating={isCtaFloating}
        action={activeAction}
        actionKey={active.id}
        iconSrc={active.icon}
        onPrev={handlePrev}
        onNext={handleNext}
      />
    </div>
  );
}

/**
 * Section shell: the heading/copy is server-rendered for SEO; the heavy
 * interactive phone demo is lazy-mounted only when it scrolls near the viewport.
 */
export default function BotsShowcaseSection() {
  return (
    <section className="relative flex w-full flex-col items-center px-4 py-20 sm:px-6 sm:py-24 lg:px-8">
      <div className="flex w-full max-w-6xl flex-col items-center gap-8">
        <LargeHeader
          chipText="Available everywhere"
          headingText="Reach GAIA from anywhere"
          subHeadingText="No new app to learn. Just open the one you already have open."
          centered
        />
        <InViewMount minHeight="640px" className="w-full">
          <BotsShowcaseDemo />
        </InViewMount>
      </div>
    </section>
  );
}

function useSectionInView(
  ref: React.RefObject<HTMLElement | null>,
  threshold: number,
): boolean {
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }
    const observer = new IntersectionObserver(
      ([entry]) => setInView(entry?.isIntersecting ?? false),
      { threshold },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref, threshold]);

  return inView;
}

function FloatingCTA({
  isFloating,
  action,
  actionKey,
  iconSrc,
  onPrev,
  onNext,
}: Readonly<{
  isFloating: boolean;
  action: ActionLink;
  actionKey: string;
  iconSrc: string;
  onPrev: () => void;
  onNext: () => void;
}>) {
  // Reserve the static-flow slot so layout never jumps when the button pops
  // into a fixed position. Rendered twice: in-flow (invisible while floating,
  // to reserve space) and fixed at the bottom while floating (fades in via opacity).
  return (
    <div className="relative flex w-full justify-center pt-2">
      <div
        aria-hidden={isFloating}
        className={isFloating ? "pointer-events-none opacity-0" : "opacity-100"}
      >
        <CTAGroup
          actionKey={actionKey}
          action={action}
          iconSrc={iconSrc}
          onPrev={onPrev}
          onNext={onNext}
        />
      </div>

      <AnimatePresence initial={false}>
        {isFloating && (
          <m.div
            key="floating"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18, ease: "easeOut" }}
            className="pointer-events-none fixed inset-x-0 bottom-6 z-[1001] flex justify-center px-4"
          >
            <div className="pointer-events-auto">
              <CTAGroup
                actionKey={actionKey}
                action={action}
                iconSrc={iconSrc}
                onPrev={onPrev}
                onNext={onNext}
              />
            </div>
          </m.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function CTAGroup({
  actionKey,
  action,
  iconSrc,
  onPrev,
  onNext,
}: Readonly<{
  actionKey: string;
  action: ActionLink;
  iconSrc: string;
  onPrev: () => void;
  onNext: () => void;
}>) {
  return (
    <div className="relative flex w-[390px] max-w-full items-center justify-center sm:w-[429px]">
      <div className="-left-24 -translate-y-1/2 absolute top-1/2 flex items-center gap-2">
        <GaiaButton
          shape="pill"
          isIconOnly
          variant="default-soft"
          aria-label="Previous platform"
          onPress={onPrev}
          tone="faint"
          hoverTone="bright"
          className="min-w-10 h-10 w-10 transition-colors"
        >
          <ArrowLeft02Icon size={24} />
        </GaiaButton>
        <GaiaButton
          shape="pill"
          isIconOnly
          variant="default-soft"
          aria-label="Next platform"
          onPress={onNext}
          tone="faint"
          hoverTone="bright"
          className="min-w-10 h-10 w-10 transition-colors"
        >
          <ArrowRight02Icon size={24} />
        </GaiaButton>
      </div>
      <PlatformCTASwitcher
        actionKey={actionKey}
        action={action}
        iconSrc={iconSrc}
      />
    </div>
  );
}

function PlatformCTASwitcher({
  actionKey,
  action,
  iconSrc,
}: Readonly<{
  actionKey: string;
  action: ActionLink;
  iconSrc: string;
}>) {
  return (
    <AnimatePresence mode="wait" initial={false}>
      <m.div
        key={actionKey}
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -4 }}
        transition={{ duration: 0.18, ease: "easeOut" }}
      >
        <PrimaryCTA action={action} iconSrc={iconSrc} />
      </m.div>
    </AnimatePresence>
  );
}

function useFloatingCta(
  phoneRef: React.RefObject<HTMLDivElement | null>,
): boolean {
  const [floating, setFloating] = useState(false);

  useEffect(() => {
    const phone = phoneRef.current;
    if (!phone) return;

    const update = (): void => {
      const phoneRect = phone.getBoundingClientRect();
      const vh = window.innerHeight;
      // Threshold is tuned so the floating button and its static-flow slot
      // line up vertically at the moment of switch — the visual position
      // doesn't jump.
      const phoneEnoughVisible = phoneRect.top < vh - 200;
      // The floating button sits at vh - 56 (bottom-6 + button height). The
      // static slot sits at phoneRect.bottom + 62 (flex gap-8 + pt-2 + half
      // button). The switch happens when the two y positions match.
      const phoneStillNearBottom = phoneRect.bottom > vh - 118;
      setFloating(phoneEnoughVisible && phoneStillNearBottom);
    };

    update();
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, [phoneRef]);

  return floating;
}

function PlatformChips({
  platforms,
  activeId,
  onSelect,
}: Readonly<{
  platforms: Platform[];
  activeId: ChatPlatform;
  onSelect: (id: ChatPlatform) => void;
}>) {
  return (
    <div
      role="tablist"
      aria-label="Choose a platform"
      className="flex flex-wrap items-center justify-center gap-2"
    >
      {platforms.map((p) => {
        const isActive = p.id === activeId;
        return (
          <Chip
            key={p.id}
            variant={isActive ? "primary" : "soft"}
            color={isActive ? "accent" : "default"}
            size="lg"
            role="tab"
            aria-selected={isActive}
            onClick={() => onSelect(p.id)}
            className="cursor-pointer select-none"
          >
            <Image
              src={p.icon}
              alt=""
              width={20}
              height={20}
              className="h-5 w-5 shrink-0 rounded"
              aria-hidden
            />
            <Chip.Label>{p.name}</Chip.Label>
          </Chip>
        );
      })}
    </div>
  );
}

function PhoneFrame({
  platform,
  messages,
}: Readonly<{
  platform: Platform;
  messages: ChatMessageItem[];
}>) {
  return (
    <div className="relative isolate sm:pb-[82px]">
      <div
        aria-hidden
        className="-z-10 pointer-events-none absolute -inset-x-[28rem] -inset-y-[20rem]"
        style={{
          backgroundImage:
            "radial-gradient(closest-side, rgba(0,187,255,0.7), rgba(0,187,255,0.25) 35%, rgba(0,187,255,0.06) 65%, transparent 80%)",
          filter: "blur(18px)",
        }}
      />
      <IPhoneMockup
        screenBackground={platform.phone.screenBackground}
        statusBarTone={platform.phone.statusBarTone}
        className="scale-[0.75] origin-top sm:scale-[1.1] sm:origin-top"
      >
        <AnimatePresence mode="wait" initial={false}>
          <m.div
            key={platform.id}
            className="flex h-full flex-col"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
          >
            <ChatDemo
              platform={platform.id}
              title={platform.demo.title}
              subtitle={platform.demo.subtitle}
              messages={messages}
            />
          </m.div>
        </AnimatePresence>
      </IPhoneMockup>
    </div>
  );
}

function PrimaryCTA({
  action,
  iconSrc,
}: Readonly<{
  action: ActionLink;
  iconSrc: string;
}>) {
  const buttonContent = (
    <span className="flex items-center gap-2">
      <Image
        src={iconSrc}
        alt=""
        width={28}
        height={28}
        aria-hidden
        className="h-7 w-7 shrink-0 rounded"
      />
      {action.label}
      <CircleArrowRight02Icon size={18} />
    </span>
  );

  if (action.external) {
    return (
      <RaisedButton
        color="#00bbff"
        className="h-10 rounded-full pr-4 pl-1.5 before:rounded-full"
        onClick={() =>
          window.open(action.href, "_blank", "noopener,noreferrer")
        }
      >
        {buttonContent}
      </RaisedButton>
    );
  }

  return (
    <SiteLink href={action.href}>
      <RaisedButton
        color="#00bbff"
        className="h-10 rounded-full pr-4 pl-1.5 before:rounded-full"
      >
        {buttonContent}
      </RaisedButton>
    </SiteLink>
  );
}
