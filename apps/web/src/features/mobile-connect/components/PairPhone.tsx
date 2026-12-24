"use client";

import { Link } from "@heroui/react";
import { ComputerIcon, SmartPhone01Icon } from "@icons";
import Image from "next/image";
import { type ReactNode, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MOBILE_INSTALL_URL } from "../constants";
import { usePairingCode } from "../hooks/usePairingCode";
import { pairingUrl } from "../utils";
import { PairingQr } from "./PairingQr";

interface StepProps {
  mark: ReactNode;
  title: string;
  description: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}

function Step({
  mark,
  title,
  description,
  children,
  footer,
}: Readonly<StepProps>) {
  return (
    <div className="overflow-hidden rounded-3xl bg-zinc-800">
      <div className="flex flex-col items-center gap-6 px-6 py-8 text-center">
        <div className="flex flex-col items-center gap-2">
          <div className="mb-2 flex h-14 items-center">{mark}</div>
          <h2 className="text-xl font-semibold text-white">{title}</h2>
          <p className="max-w-sm text-pretty text-sm text-zinc-400">
            {description}
          </p>
        </div>
        {children}
      </div>
      {footer ? (
        <div className="flex items-center justify-between bg-zinc-900/40 px-4 py-3">
          {footer}
        </div>
      ) : null}
    </div>
  );
}

const gaiaMark = (size: number) => (
  <Image
    src="/images/logos/logo.webp"
    alt=""
    width={size}
    height={size}
    className="object-contain"
  />
);

function GetAppStep({
  installUrl,
  onContinue,
  onCancel,
}: Readonly<{
  installUrl: string;
  onContinue: () => void;
  onCancel?: () => void;
}>) {
  return (
    <Step
      mark={gaiaMark(56)}
      title="Get GAIA for iPhone"
      description="Point your iPhone camera at this code to download the app."
      footer={
        <>
          {onCancel ? (
            <GaiaButton variant="text" onPress={onCancel}>
              Cancel
            </GaiaButton>
          ) : (
            <span />
          )}
          <GaiaButton data-testid="pair-phone-continue" onPress={onContinue}>
            Continue
          </GaiaButton>
        </>
      }
    >
      <PairingQr value={installUrl} label="QR code to download GAIA" />
      <Link
        href={installUrl}
        target="_blank"
        rel="noreferrer"
        className="text-sm"
      >
        Open the download page
      </Link>
    </Step>
  );
}

function PairStep({
  onBack,
  backLabel,
}: Readonly<{
  onBack?: () => void;
  backLabel: string;
}>) {
  const { code, isError, retry } = usePairingCode();
  return (
    <Step
      mark={
        <div className="flex items-center gap-3 text-zinc-300">
          <span className="flex size-12 items-center justify-center rounded-full bg-zinc-700">
            <ComputerIcon className="size-6" />
          </span>
          <span className="flex gap-1" aria-hidden>
            <span className="size-1 rounded-full bg-zinc-500" />
            <span className="size-1 rounded-full bg-zinc-500" />
            <span className="size-1 rounded-full bg-zinc-500" />
          </span>
          <span className="flex size-12 items-center justify-center rounded-full bg-zinc-700">
            <SmartPhone01Icon className="size-6" />
          </span>
        </div>
      }
      title="Pair your phone"
      description={
        <>
          Open GAIA on your phone and tap{" "}
          <span className="font-medium text-zinc-200">
            Scan from your computer
          </span>
          , or use the iPhone camera.
        </>
      }
      footer={
        onBack ? (
          <GaiaButton variant="text" onPress={onBack}>
            {backLabel}
          </GaiaButton>
        ) : null
      }
    >
      {isError ? (
        <div
          data-testid="connect-phone-error"
          className="flex h-64 flex-col items-center justify-center gap-3 text-sm text-zinc-400"
        >
          Couldn&apos;t create a sign-in code.
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={() => void retry()}
          >
            Try again
          </GaiaButton>
        </div>
      ) : (
        <PairingQr
          value={code ? pairingUrl(code) : null}
          label="QR code to sign in to GAIA on your phone"
        />
      )}
      <p className="text-xs text-zinc-500">
        This code signs in to your account. Don&apos;t share it.
      </p>
    </Step>
  );
}

/** Get the app, then pair it. The first step waits for a public download link. */
export function PairPhone({ onCancel }: Readonly<{ onCancel?: () => void }>) {
  const [hasApp, setHasApp] = useState(MOBILE_INSTALL_URL === null);

  if (MOBILE_INSTALL_URL && !hasApp) {
    return (
      <GetAppStep
        installUrl={MOBILE_INSTALL_URL}
        onContinue={() => setHasApp(true)}
        onCancel={onCancel}
      />
    );
  }
  return MOBILE_INSTALL_URL ? (
    <PairStep onBack={() => setHasApp(false)} backLabel="Back" />
  ) : (
    <PairStep onBack={onCancel} backLabel="Cancel" />
  );
}
