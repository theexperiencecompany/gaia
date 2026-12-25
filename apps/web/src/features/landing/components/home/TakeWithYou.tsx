import {
  AppleIcon,
  ArrowUp02Icon,
  Calendar03Icon,
  InboxIcon,
  PlusSignIcon,
  SourceCodeIcon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import Image from "next/image";
import { SiteLink } from "@/components/seo/SiteLink";
import { appConfig } from "@/config/appConfig";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { StoreButton } from "@/features/landing/components/home/StoreButton";
import { Phone, SAFE_TOP } from "@/features/landing/components/phone/Phone";
import { Mascot } from "@/features/mascot/components/Mascot";
import { DEFAULT_MASCOT } from "@/features/mascot/config/mascot";

const SUGGESTIONS = [
  { icon: InboxIcon, text: "Go through my unread emails" },
  { icon: Calendar03Icon, text: "Prep me for tomorrow's meetings" },
  { icon: SourceCodeIcon, text: "Tell me when the build is green" },
] as const;

/** The phone app's new chat, as it opens in the morning. */
function PhoneApp() {
  return (
    <div
      className="flex h-full flex-col bg-page px-3.5 pb-7"
      style={{ paddingTop: SAFE_TOP }}
    >
      <div className="mt-10 flex flex-col items-center gap-5">
        <Mascot
          look={DEFAULT_MASCOT}
          size={128}
          isAlive
          pokeLabel="Say hi to GAIA"
        />
        <p className="text-2xl font-semibold text-ink-strong">
          Good morning, Ada
        </p>
      </div>
      <ul className="mt-14 space-y-5 px-3 pb-6">
        {SUGGESTIONS.map(({ icon: Icon, text }) => (
          <li
            key={text}
            className="flex items-center gap-3 text-[15px] text-ink-body"
          >
            <Icon className="size-4.5 text-ink-muted" />
            {text}
          </li>
        ))}
      </ul>
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          pad: "none",
          className: "p-3.5",
        })}
      >
        <p className="px-1 text-ink-faint">What can I do for you today?</p>
        <div className="mt-3 flex justify-between">
          {[PlusSignIcon, ArrowUp02Icon].map((Icon) => (
            <span
              key={Icon.name}
              className="flex size-9 items-center justify-center rounded-full bg-page text-ink"
            >
              <Icon className="size-4.5" />
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

/** The apps: the phone first, the computer beside it. */
export function TakeWithYou() {
  return (
    <section className="mx-auto max-w-6xl px-3 sm:px-5">
      <div className="grid overflow-hidden rounded-[2.75rem] bg-panel md:grid-cols-2">
        <div className="flex flex-col justify-center p-8 sm:p-14">
          <HomeHeading isBeside title="Take it with you">
            The same GAIA, with the same memory, on your phone and your
            computer.
          </HomeHeading>
          <div className="mt-8 flex flex-wrap gap-2.5">
            <StoreButton
              store="App Store"
              href={appConfig.site.mobileApps.appStore}
              device="iPhone"
            >
              <AppleIcon className="size-5" />
            </StoreButton>
            <StoreButton
              store="Google Play"
              href={appConfig.site.mobileApps.googlePlay}
              device="Android phone"
            >
              <Image
                src="/images/icons/google_play.svg"
                alt=""
                width={18}
                height={18}
              />
            </StoreButton>
          </div>
          <SiteLink
            href="/download"
            className="mt-5 w-max text-ink-muted underline-offset-4 hover:text-ink hover:underline"
          >
            Or get it for Mac, Windows and Linux
          </SiteLink>
        </div>
        <div className="flex h-120 items-start justify-center overflow-hidden px-6 max-md:h-96 md:pt-14">
          <Phone label="The GAIA app">
            <PhoneApp />
          </Phone>
        </div>
      </div>
    </section>
  );
}
