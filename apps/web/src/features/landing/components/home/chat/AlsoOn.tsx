import { InternetIcon, WindowsNewIcon } from "@icons";
import { SiteLink } from "@/components/seo/SiteLink";

/** A mark the icon set lacks, in the colour of the text. */

/** Where else GAIA lives, in one quiet line under the chat apps. The sizes differ so that the marks look the same size. */
export function AlsoOn() {
  return (
    <SiteLink
      href="/download"
      aria-label="Also on the web, your phone and your computer"
      className="mt-3 ml-4 flex h-12 w-max items-center gap-2 text-ink-faint transition-colors hover:text-ink"
    >
      <span className="mr-1.5 copy-lead">Also on</span>
      <InternetIcon className="size-5" />
      <span
        className="h-4.75 w-4.25 bg-current mask-mark"
        style={{ "--mark": "url(/images/icons/apple.svg)" }}
      />
      <WindowsNewIcon className="size-5.25" />
      <span
        className="size-6 bg-current mask-mark"
        style={{ "--mark": "url(/images/icons/android.svg)" }}
      />
    </SiteLink>
  );
}
