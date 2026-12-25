"use client";

import { useEffect, useState } from "react";

const MINUTE_MS = 60_000;

/** The time now, a minute fresh. */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const tick = setInterval(() => setNow(new Date()), MINUTE_MS);
    return () => clearInterval(tick);
  }, []);
  return now;
}
