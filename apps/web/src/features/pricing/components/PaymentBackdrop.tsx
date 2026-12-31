import Image from "next/image";
import { GlowBackdrop } from "@/components/ui/GlowBackdrop";

/**
 * Full-bleed wallpaper for the payment result pages: the shared bands glow
 * over the page background, softened with the page colour so the card stays legible. Decorative — ignores pointer events.
 */
export function PaymentBackdrop() {
  return (
    <div
      aria-hidden
      className="pointer-events-none absolute inset-0 overflow-hidden bg-page"
    >
      <GlowBackdrop glow="bands">
        <Image
          src="/images/wallpapers/bands_gradient_1.webp"
          alt=""
          fill
          priority
          sizes="100vw"
          className="absolute inset-0 h-full w-full object-cover"
        />
      </GlowBackdrop>
      {/* Soften for card contrast */}
      <div className="absolute inset-0 bg-page opacity-15" />
    </div>
  );
}
