import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { AsksFirst } from "@/features/landing/components/home/traits/AsksFirst";
import { MorningBrief } from "@/features/landing/components/home/traits/MorningBrief";
import { Plates } from "@/features/landing/components/home/traits/Plates";
import { Remembers } from "@/features/landing/components/home/traits/Remembers";
import { SaidOnce } from "@/features/landing/components/home/traits/SaidOnce";
import { SpeaksUp } from "@/features/landing/components/home/traits/SpeaksUp";
import { Tile } from "@/features/landing/components/home/traits/Tile";

/** What makes a great assistant, whatever your work is: one trait to a tile. */
export function Traits() {
  return (
    <section>
      <HomeHeading title="An assistant that just works" />
      <ul className="mx-auto mt-14 grid max-w-6xl gap-4 px-3 sm:px-5 lg:grid-cols-3">
        <Tile
          title="Takes it off your plate."
          text="One list, and most of it isn't yours to do anymore."
        >
          <Plates />
        </Tile>
        <Tile
          title="Your morning briefing."
          text="What matters today, and what's already done."
        >
          <MorningBrief />
        </Tile>
        <Tile
          title="Texts you first."
          text="When something clashes, runs late or runs out."
        >
          <SpeaksUp />
        </Tile>
        <Tile
          title="Asks when it matters."
          text="You get the last word on what's sent, booked or paid."
        >
          <AsksFirst />
        </Tile>
        <Tile
          title="Ask once."
          text="It gets done every week after that, without you asking again."
        >
          <SaidOnce />
        </Tile>
        <Tile
          title="Never forgets."
          text="Even the things you said in passing."
        >
          <Remembers />
        </Tile>
      </ul>
    </section>
  );
}
