import { InternetIcon, WindowsNewIcon } from "@icons";
import { SiteLink } from "@/components/seo/SiteLink";

/** A mark the icon set lacks, in the colour of the text. */
const markOf = (file: string) => {
  const mask = `url(/images/icons/${file}.svg) center / contain no-repeat`;
  return { mask, WebkitMask: mask };
};

/** Where else GAIA lives, in one quiet line under the chat apps. The sizes differ so that the marks look the same size. */
export function AlsoOn() {
  return (
    <SiteLink
      href="/download"
      aria-label="Also on the web, your phone and your computer"
      className="mt-3 ml-4 flex h-12 w-max items-center gap-2 text-ink-faint transition-colors hover:text-ink"
    >
      <span className="mr-1.5 text-[17px]">Also on</span>
      <InternetIcon className="size-5" />
      <span className="h-4.75 w-4.25 bg-current" style={markOf("apple")} />
      <WindowsNewIcon className="size-5.25" />
      <span className="size-6 bg-current" style={markOf("android")} />
    </SiteLink>
  );
}
