"use client";

import { Modal } from "@heroui/react";
import { QrCodeIcon } from "@icons";
import { useCallback, useEffect, useRef, useState } from "react";
import QRCode from "react-qr-code";
import { GaiaButton } from "@/components/shared/GaiaButton";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(
  /\/+$/,
  "",
);
const API_ORIGIN = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(
  /\/api\/v1\/?$/,
  "",
);

const QR_SIZE = 204;
/** Equal white margin on all four sides of the QR. */
const QR_PADDING = 20;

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
 * Settings entry + HeroUI modal: mints a one-time code for this web account
 * and shows a QR pointing at `/connect-phone`. The iPhone Camera opens Gaia
 * and signs the phone in.
 */
export function LinkMobileButton() {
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
            ? "Sign in first, then try again."
            : "Couldn't create a code. Try again.",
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
          : "Couldn't create a code. Try again.",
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

  // The settings tab shows the QR as soon as it opens; Show QR reopens it later.
  const autoOpenedRef = useRef(false);
  useEffect(() => {
    if (autoOpenedRef.current) return;
    autoOpenedRef.current = true;
    handleOpen();
  }, [handleOpen]);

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
      <GaiaButton
        data-testid="connect-phone-button"
        size="sm"
        variant="accent-soft"
        onPress={handleOpen}
      >
        <QrCodeIcon className="size-4" />
        Show QR
      </GaiaButton>

      <Modal
        isOpen={open}
        onOpenChange={(next) => {
          if (!next) handleClose();
        }}
      >
        <Modal.Backdrop>
          <Modal.Container placement="center" size="xs">
            <Modal.Dialog data-testid="connect-phone-modal">
              <Modal.CloseTrigger
                aria-label="Close"
                data-testid="connect-phone-close"
              />
              <Modal.Header className="items-center text-center">
                <Modal.Heading>Link mobile</Modal.Heading>
              </Modal.Header>
              <Modal.Body className="flex flex-col items-center gap-3">
                <div
                  data-testid="connect-phone-qr"
                  className="flex items-center justify-center overflow-hidden rounded-2xl bg-white"
                  style={{
                    width: QR_SIZE + QR_PADDING * 2,
                    height: QR_SIZE + QR_PADDING * 2,
                    padding: QR_PADDING,
                  }}
                >
                  {qrValue ? (
                    <QRCode
                      value={qrValue}
                      size={QR_SIZE}
                      bgColor="#ffffff"
                      fgColor="#09090b"
                      aria-label="QR code to link Gaia on your phone"
                    />
                  ) : (
                    <span
                      role="status"
                      aria-label="Creating code"
                      className="size-6 animate-spin rounded-full border-2 border-zinc-300 border-t-zinc-900"
                    />
                  )}
                </div>

                {error ? (
                  <p
                    data-testid="connect-phone-error"
                    className="text-center text-sm text-red-400"
                  >
                    {error}
                  </p>
                ) : (
                  <p
                    data-testid="connect-phone-countdown"
                    className="text-xs font-medium tabular-nums text-zinc-400"
                  >
                    {code
                      ? secondsLeft > 0
                        ? `Expires in ${formatCountdown(secondsLeft)}`
                        : "Refreshing…"
                      : "Creating code…"}
                  </p>
                )}
              </Modal.Body>
              <Modal.Footer className="justify-center">
                <GaiaButton
                  data-testid="connect-phone-refresh"
                  size="sm"
                  variant="default-soft"
                  onPress={() => void createCode()}
                  isDisabled={loading}
                >
                  New code
                </GaiaButton>
              </Modal.Footer>
            </Modal.Dialog>
          </Modal.Container>
        </Modal.Backdrop>
      </Modal>
    </>
  );
}
