"use client";

import { QrCodeIcon } from "@icons";
import { useCallback, useEffect, useRef, useState } from "react";
import QRCode from "react-qr-code";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(
  /\/+$/,
  "",
);
const API_ORIGIN = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(
  /\/api\/v1\/?$/,
  "",
);

function apiOrigin(): string {
  return (process.env.NEXT_PUBLIC_MOBILE_API_ORIGIN ?? API_ORIGIN).replace(
    /\/+$/,
    "",
  );
}

function connectBase(): string {
  const configured = process.env.NEXT_PUBLIC_MOBILE_CONNECT_BASE_URL;
  if (configured) return configured.replace(/\/+$/, "");
  if (typeof window !== "undefined") return window.location.origin;
  return "";
}

function formatCountdown(seconds: number): string {
  const safe = Math.max(0, seconds);
  const minutes = Math.floor(safe / 60);
  const rest = safe % 60;
  return `${minutes}:${String(rest).padStart(2, "0")}`;
}

interface QrCodeResponse {
  code: string;
  expires_in: number;
}

/**
 * Sidebar entry + modal: mints a one-time QR code for this signed-in web
 * account and shows a QR pointing at `/connect-phone`. Scanning with the
 * iPhone Camera opens Gaia and signs the phone in.
 */
export function ConnectPhoneButton() {
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState<string | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const refreshTimer = useRef<number | null>(null);

  const createCode = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/mobile-auth/qr`, {
        method: "POST",
        credentials: "include",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "x-timezone":
            Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
        },
      });
      if (!response.ok) {
        throw new Error(
          response.status === 401
            ? "Sign in to Gaia chat first, then try again."
            : "Could not create a QR code. Please try again.",
        );
      }
      const data = (await response.json()) as QrCodeResponse;
      setCode(data.code);
      setSecondsLeft(data.expires_in);
    } catch (cause) {
      setCode(null);
      setSecondsLeft(0);
      setError(
        cause instanceof Error
          ? cause.message
          : "Could not create a QR code. Please try again.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  const handleOpen = useCallback(() => {
    setOpen(true);
    setCode(null);
    setSecondsLeft(0);
    void createCode();
  }, [createCode]);

  const handleClose = useCallback(() => {
    setOpen(false);
    setCode(null);
    setError(null);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") handleClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleClose, open]);

  useEffect(() => {
    if (!open || !code) return;
    const interval = window.setInterval(() => {
      setSecondsLeft((current) => Math.max(0, current - 1));
    }, 1000);
    return () => window.clearInterval(interval);
  }, [code, open]);

  // Refresh automatically when the short-lived code runs out while the modal is open.
  useEffect(() => {
    if (!open || !code || secondsLeft > 0 || loading) return;
    if (refreshTimer.current) window.clearTimeout(refreshTimer.current);
    refreshTimer.current = window.setTimeout(() => {
      void createCode();
    }, 250);
    return () => {
      if (refreshTimer.current) window.clearTimeout(refreshTimer.current);
    };
  }, [code, createCode, loading, open, secondsLeft]);

  const qrValue = code
    ? `${connectBase()}/connect-phone?code=${encodeURIComponent(code)}&api=${encodeURIComponent(apiOrigin())}`
    : null;

  return (
    <>
      <button
        type="button"
        data-testid="connect-phone-button"
        onClick={handleOpen}
        className="mb-3 flex w-full items-center justify-start gap-2 rounded-xl px-3 py-2 text-sm font-medium text-zinc-300 transition hover:bg-white/5 hover:text-white"
      >
        <QrCodeIcon width={18} height={18} />
        Connect phone
      </button>

      {open ? (
        <div
          className="fixed inset-0 z-[120] flex items-center justify-center p-4"
          data-testid="connect-phone-modal"
        >
          <button
            type="button"
            aria-label="Close connect phone dialog"
            data-testid="connect-phone-backdrop"
            onClick={handleClose}
            className="absolute inset-0 cursor-default bg-black/70 backdrop-blur-sm"
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Sign in on your phone"
            className="relative w-full max-w-sm rounded-3xl border border-white/10 bg-zinc-950/95 p-6 text-left shadow-2xl"
          >
            <div className="mb-4 flex items-start justify-between gap-4">
              <div>
                <h2 className="text-lg font-semibold text-white">
                  Sign in on your phone
                </h2>
                <p className="mt-1 text-sm leading-5 text-zinc-400">
                  Scan this code with your iPhone Camera. It opens Gaia and
                  signs you in to this account.
                </p>
              </div>
              <button
                type="button"
                aria-label="Close"
                data-testid="connect-phone-close"
                onClick={handleClose}
                className="flex size-8 shrink-0 items-center justify-center rounded-full text-zinc-400 transition hover:bg-white/10 hover:text-white"
              >
                ✕
              </button>
            </div>

            <div
              data-testid="connect-phone-qr"
              className="flex min-h-[236px] items-center justify-center rounded-2xl bg-white p-4"
            >
              {qrValue ? (
                <QRCode
                  value={qrValue}
                  size={204}
                  bgColor="#ffffff"
                  fgColor="#09090b"
                  aria-label="QR code to open Gaia on your phone"
                />
              ) : (
                <div className="flex flex-col items-center gap-2 text-zinc-500">
                  <span className="size-6 animate-spin rounded-full border-2 border-zinc-300 border-t-zinc-900" />
                  <span className="text-xs font-medium">
                    {loading ? "Creating code…" : "No code yet"}
                  </span>
                </div>
              )}
            </div>

            {error ? (
              <p
                data-testid="connect-phone-error"
                className="mt-3 text-sm text-red-400"
              >
                {error}
              </p>
            ) : null}

            <div className="mt-4 flex items-center justify-between gap-3">
              <span
                data-testid="connect-phone-countdown"
                className="text-xs font-medium text-zinc-400"
              >
                {code
                  ? secondsLeft > 0
                    ? `Code expires in ${formatCountdown(secondsLeft)}`
                    : "Refreshing code…"
                  : "Single-use code, valid for 2 minutes"}
              </span>
              <button
                type="button"
                data-testid="connect-phone-refresh"
                onClick={() => void createCode()}
                disabled={loading}
                className="rounded-full border border-white/10 bg-white/5 px-3 py-1.5 text-xs font-semibold text-zinc-200 transition hover:bg-white/10 disabled:opacity-50"
              >
                New code
              </button>
            </div>

            <p className="mt-4 text-xs leading-5 text-zinc-500">
              Don&apos;t have Gaia on your phone yet? Install the app, then scan
              a fresh code here. The code works once and only for your account.
            </p>
          </div>
        </div>
      ) : null}
    </>
  );
}
