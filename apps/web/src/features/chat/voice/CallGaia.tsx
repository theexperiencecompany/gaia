"use client";

import { useEffect, useRef, useState } from "react";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { callSound } from "@/features/chat/voice/sound";
import { useCall } from "@/stores/voiceModeStore";
import styles from "./voice.module.css";

/** By now its flight from the chat is over. */
const LANDS_MS = 850;
const SIZE = 84;
/** How far a loud word stretches it, and how much narrower it is then. */
const TALLER = 0.05;
const NARROWER = 0.02;

/** GAIA talks with its whole body, its foot staying where it is. */
function useTalking(isTalking: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const body = ref.current;
    if (!body || !isTalking) return;
    let frame = 0;
    const talk = () => {
      frame = requestAnimationFrame(talk);
      const { gaia } = callSound;
      body.style.scale = `${1 - gaia * NARROWER} ${1 + gaia * TALLER}`;
    };
    talk();
    return () => {
      cancelAnimationFrame(frame);
      body.style.scale = "";
    };
  }, [isTalking]);
  return ref;
}

/** GAIA in a call: it floats, nods at each breath you take, and comes up out of the light to work and to answer. */
export function CallGaia() {
  const { phase, heard, isMuted } = useCall();
  const bodyRef = useTalking(phase === "gaia");
  // It lands where all of it can be seen, and only then goes down to listen.
  const [isLanding, setIsLanding] = useState(true);
  useEffect(() => {
    const timer = setTimeout(() => setIsLanding(false), LANDS_MS);
    return () => clearTimeout(timer);
  }, []);
  // The last word may still be on its way: a breath is what follows a stop.
  const breaths = heard.match(/[,.?!] /g)?.length ?? 0;
  return (
    <div
      className={styles.rise}
      data-phase={phase}
      data-muted={isMuted || undefined}
      data-landing={isLanding || undefined}
    >
      <div key={breaths} className={breaths ? styles.nod : undefined}>
        <div className={styles.float}>
          <div ref={bodyRef} className="origin-bottom">
            <GaiaSlot name="voice" size={SIZE} />
          </div>
        </div>
      </div>
    </div>
  );
}
