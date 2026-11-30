/**
 * The home page's two chat surfaces, ported from
 * apps/web/src/features/landing/components/iphone/{ChatDemo,IPhoneMockup}.tsx
 * and demo/{DemoSidebar,DemoChatHeader,DummyComposer,DemoChatTab}.tsx.
 *
 * Everything here is the resting frame. The React components replay their
 * threads when they scroll into view (`play`, `useStaggeredMessages`, the
 * demo's timer loop) and the sidebar opens from a `window.innerWidth` effect;
 * this port paints the frame before the first tick: an empty thread for the
 * split showcases, the first message for the bots showcase, and the sidebar
 * open only at the `lg` breakpoint the React effect uses.
 *
 * `next/image` is replaced by a plain `<img>` at the same src and box, and
 * `motion` elements by the box they settle into.
 */

export { DemoWindow } from "./homeDemoWindow";
export { HomeGlyph } from "./homeGlyph";
export { IMessageDemo } from "./homeIMessage";
export type { ChatMessage } from "./homeMessages";
export { WhatsAppPhone } from "./homePhone";
export { TelegramDemo } from "./homeTelegram";
export { WhatsAppDemo } from "./homeWhatsApp";
