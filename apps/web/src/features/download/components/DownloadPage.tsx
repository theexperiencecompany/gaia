"use client";

import { ButtonGroup, Chip, Dropdown, Menu } from "@heroui/react";
import { ArrowRight02Icon } from "@icons";
import Image from "next/image";
import Link from "next/link";
import type { ReactNode } from "react";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown, ChevronRight } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { PageGaia } from "@/components/shared/PageGaia";
import ProgressiveImage from "@/components/ui/ProgressiveImage";
import { appConfig } from "@/config/appConfig";
import { GITHUB_RELEASES_BASE } from "@/features/download/constants";
import GetStartedButton from "@/features/landing/components/shared/GetStartedButton";
import {
  type DesktopArch,
  type DesktopOS,
  usePlatformDetection,
} from "@/hooks/ui/usePlatformDetection";
import { track } from "@/lib/analytics";
import { getImageDimensions } from "@/lib/imageDimensions";

const DESKTOP_OSES: DesktopOS[] = ["mac", "windows", "linux"];

const APPLE_ICON = getImageDimensions("/images/icons/apple.svg");
const GOOGLE_PLAY_ICON = getImageDimensions("/images/icons/google_play.svg");

const OS_META: Record<DesktopOS, { name: string; icon: string }> = {
  mac: { name: "macOS", icon: "/images/icons/apple.svg" },
  windows: { name: "Windows", icon: "/images/icons/windows.svg" },
  linux: { name: "Linux", icon: "/images/icons/linux.svg" },
};

// Reusable section layout component
interface DownloadSectionLayoutProps {
  webpSrc: string;
  pngSrc?: string;
  imageAlt: string;
  imagePosition?: "left" | "right";
  imageClassName?: string;
  /** The picture is cut out, so it lies on the page with no panel behind it. */
  isCutOut?: boolean;
  chip?: ReactNode;
  title: string;
  description: string;
  actions: ReactNode;
  extraContent?: ReactNode;
  /** False for a section that starts below the fold on every viewport. */
  imagePriority?: boolean;
  imageWidth?: number;
  imageHeight?: number;
  imageSizes?: string | null;
}

function DownloadSectionLayout({
  webpSrc,
  pngSrc,
  imageAlt,
  imagePosition = "left",
  imageClassName = "object-cover object-bottom",
  isCutOut = false,
  chip,
  title,
  description,
  actions,
  extraContent,
  imagePriority = true,
  imageWidth = 1920,
  imageHeight = 1080,
  imageSizes = "(max-width: 768px) 100vw, 600px",
}: Readonly<DownloadSectionLayoutProps>) {
  return (
    <section className="w-full max-w-6xl px-4 py-11 sm:px-6">
      <div
        className={`grid grid-cols-1 items-center gap-8 md:gap-16 ${imagePosition === "right" ? "md:grid-cols-[1fr_1.25fr]" : "md:grid-cols-[1.25fr_1fr]"}`}
      >
        {/* Image */}
        <div
          className={`relative aspect-video w-full ${isCutOut ? "" : "overflow-hidden rounded-[2.75rem] bg-panel"} ${imagePosition === "right" ? "md:order-2" : ""}`}
        >
          <ProgressiveImage
            webpSrc={webpSrc}
            pngSrc={pngSrc}
            alt={imageAlt}
            className={imageClassName}
            priority={imagePriority}
            sizes={imageSizes}
            width={imageWidth}
            height={imageHeight}
          />
        </div>

        {/* Content */}
        <div className="flex flex-col items-center gap-6 text-center md:items-start md:text-left">
          {chip}
          <div className="flex flex-col gap-2">
            <h2 className="title-section">{title}</h2>
            <p className="text-lg text-ink-muted">{description}</p>
          </div>

          {actions}

          {extraContent}
        </div>
      </div>
    </section>
  );
}

// One download control for a desktop OS: an arch chooser (x64/ARM) when more
// than one binary is published, a single button when only one is, a loading
// state while resolving, and a releases-page fallback if the lookup fails.
function DesktopDownloadButton({
  os,
  isPrimary = false,
}: Readonly<{
  os: DesktopOS;
  isPrimary?: boolean;
}>) {
  const { desktopDownloads, detectedDesktop, isDesktopReleaseLoading } =
    usePlatformDetection();
  const [overrideArch, setOverrideArch] = useState<DesktopArch | null>(null);

  const meta = OS_META[os];
  const available = desktopDownloads[os].filter((v) => v.downloadUrl);
  const buttonVariant = isPrimary ? "primary" : "default-soft";
  const iconSize = getImageDimensions(meta.icon);

  const icon = (
    <div className="relative h-4 w-4">
      <Image
        src={meta.icon}
        alt=""
        width={iconSize.width}
        height={iconSize.height}
        sizes="16px"
        // The desktop buttons sit in the page's first section.
        loading="eager"
        className="absolute inset-0 h-full w-full object-contain"
      />
    </div>
  );

  const baseLabel = isPrimary ? `Download for ${meta.name}` : meta.name;

  if (isDesktopReleaseLoading) {
    return (
      <GaiaButton variant={buttonVariant} isPending>
        {icon}
        {baseLabel}
      </GaiaButton>
    );
  }

  if (available.length === 0) {
    return (
      <LinkButton
        href={GITHUB_RELEASES_BASE}
        target="_blank"
        rel="noopener noreferrer"
        variant={buttonVariant}
        onClick={() => {
          track("navigation:cta_clicked", {
            destination: "github_releases",
            os,
          });
        }}
      >
        {icon}
        {baseLabel}
      </LinkButton>
    );
  }

  const defaultArch =
    detectedDesktop?.os === os &&
    available.some((v) => v.arch === detectedDesktop.arch)
      ? detectedDesktop.arch
      : available[0].arch;
  const effectiveArch =
    overrideArch && available.some((v) => v.arch === overrideArch)
      ? overrideArch
      : defaultArch;
  const selected =
    available.find((v) => v.arch === effectiveArch) ?? available[0];

  // Surface the selected arch only when there's a real choice to make.
  const label =
    available.length > 1 ? `${baseLabel} (${selected.label})` : baseLabel;

  const mainButton = (
    <LinkButton
      href={selected.downloadUrl ?? "#"}
      target="_blank"
      rel="noopener noreferrer"
      variant={buttonVariant}
      onClick={() => {
        track("navigation:cta_clicked", {
          destination: "download",
          os,
        });
      }}
    >
      {icon}
      {label}
    </LinkButton>
  );

  if (available.length === 1) {
    return mainButton;
  }

  return (
    <ButtonGroup>
      {mainButton}
      <Dropdown>
        <GaiaButton
          aria-label="Choose architecture"
          isIconOnly
          variant={buttonVariant}
        >
          <ChevronDown width={17} height={17} />
        </GaiaButton>
        <Dropdown.Popover placement="bottom end">
          <Menu
            disallowEmptySelection
            aria-label={`${meta.name} architecture options`}
            selectedKeys={new Set([effectiveArch])}
            selectionMode="single"
            onSelectionChange={(keys) =>
              setOverrideArch(Array.from(keys)[0] as DesktopArch)
            }
          >
            {available.map((variant) => (
              <Menu.Item
                key={variant.arch}
                id={variant.arch}
                textValue={variant.label}
              >
                <div className="flex flex-col">
                  <span>{variant.label}</span>
                  <span className="text-xs text-ink-muted">
                    {variant.description}
                  </span>
                </div>
              </Menu.Item>
            ))}
          </Menu>
        </Dropdown.Popover>
      </Dropdown>
    </ButtonGroup>
  );
}

function DesktopSection() {
  const { detectedDesktop } = usePlatformDetection();
  const primaryOs: DesktopOS = detectedDesktop?.os ?? "mac";
  const secondaryOses = DESKTOP_OSES.filter((os) => os !== primaryOs);

  return (
    <DownloadSectionLayout
      webpSrc="/images/screenshots/desktop_dock.webp"
      pngSrc="/images/screenshots/desktop_dock.png"
      imageAlt="GAIA Desktop App"
      imagePosition="left"
      title="Download for Desktop"
      chip={
        <Chip variant="soft" color="success">
          Beta
        </Chip>
      }
      description="Get the native desktop experience with enhanced performance."
      actions={
        <div className="flex flex-col items-center gap-3 md:items-start">
          <DesktopDownloadButton os={primaryOs} isPrimary />
          <div className="flex flex-wrap justify-center gap-2 md:justify-start">
            {secondaryOses.map((os) => (
              <DesktopDownloadButton key={os} os={os} />
            ))}
          </div>
        </div>
      }
      extraContent={
        <div className="flex items-center gap-4 text-sm text-ink-faint">
          <Link
            href={GITHUB_RELEASES_BASE}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 transition hover:text-ink-body"
          >
            All releases
            <ArrowRight02Icon className="h-4 w-4" />
          </Link>
          <Link
            href="https://docs.heygaia.io/release-notes"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 transition hover:text-ink-body"
          >
            Release Notes
            <ArrowRight02Icon className="h-4 w-4" />
          </Link>
        </div>
      }
    />
  );
}

function MobileSection() {
  return (
    <DownloadSectionLayout
      webpSrc="/images/screenshots/phone_cutout.webp"
      imageAlt="GAIA Mobile App"
      imagePosition="right"
      imageClassName="object-cover object-center"
      isCutOut
      imagePriority={false}
      imageWidth={1600}
      imageHeight={900}
      chip={
        <Chip variant="soft" color="warning">
          Waitlist
        </Chip>
      }
      title="Mobile Apps"
      description="GAIA for iOS and Android is currently in development."
      actions={
        <div className="flex flex-col gap-3">
          <LinkButton
            variant="default-soft"
            href={appConfig.site.mobileWaitlist}
            target="_blank"
            rel="noopener noreferrer"
            onClick={() => {
              track("cta:get_started_clicked", {});
            }}
          >
            Sign up for waitlist <ChevronRight width={17} height={17} />
          </LinkButton>
          <div className="flex flex-wrap gap-2">
            <GaiaButton variant="default-soft" isDisabled>
              <div className="relative h-4 w-4">
                <Image
                  src="/images/icons/apple.svg"
                  alt=""
                  width={APPLE_ICON.width}
                  height={APPLE_ICON.height}
                  sizes="16px"
                  className="absolute inset-0 h-full w-full object-contain"
                />
              </div>
              App Store
            </GaiaButton>
            <GaiaButton variant="default-soft" isDisabled>
              <div className="relative h-4 w-4">
                <Image
                  src="/images/icons/google_play.svg"
                  alt=""
                  width={GOOGLE_PLAY_ICON.width}
                  height={GOOGLE_PLAY_ICON.height}
                  sizes="16px"
                  className="absolute inset-0 h-full w-full object-contain"
                />
              </div>
              Google Play
            </GaiaButton>
          </div>
        </div>
      }
      extraContent={
        <div className="flex items-center gap-4 text-sm text-ink-faint">
          <Link
            href="https://docs.heygaia.io/release-notes"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 transition hover:text-ink-body"
          >
            Release Notes
            <ArrowRight02Icon className="h-4 w-4" />
          </Link>
        </div>
      }
    />
  );
}

function WebSection() {
  return (
    <DownloadSectionLayout
      webpSrc="/images/screenshots/website_tab.webp"
      pngSrc="/images/screenshots/website_tab.png"
      imageAlt="GAIA Web App"
      imagePosition="left"
      imageClassName="object-cover object-top"
      imagePriority={false}
      title="Get Started on the Web"
      description="No download required. Access GAIA directly from your browser."
      actions={<GetStartedButton />}
      extraContent={
        <div className="flex items-center gap-4 text-sm text-ink-faint">
          <Link
            href="/signup"
            className="flex items-center gap-1 transition hover:text-ink-body"
          >
            Create your account
            <ArrowRight02Icon className="h-4 w-4" />
          </Link>
          <Link
            href="https://docs.heygaia.io/release-notes"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 transition hover:text-ink-body"
          >
            Release Notes
            <ArrowRight02Icon className="h-4 w-4" />
          </Link>
        </div>
      }
    />
  );
}

export default function DownloadPage() {
  return (
    <div className="relative flex min-h-screen w-full flex-col items-center">
      <section className="flex w-full max-w-5xl flex-col items-center gap-4 px-6 pt-32 pb-8">
        <PageGaia pose="download" />
        <h1 className="title-page text-center">Download GAIA</h1>
        <p className="max-w-xl text-center text-lg text-ink-muted">
          Available for macOS, Windows and Linux. Choose your platform below.
        </p>
      </section>

      <DesktopSection />
      <MobileSection />
      <WebSection />
    </div>
  );
}
