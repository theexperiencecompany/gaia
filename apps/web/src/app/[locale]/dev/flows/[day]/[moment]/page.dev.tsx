"use client";

import { notFound, useParams } from "next/navigation";

import { DAYS } from "@/features/tasks/dev/flows/days";
import { Screen } from "@/features/tasks/dev/flows/Screen";

/** One moment's screen by itself, to open as a frame in a design tool. */
export default function MomentPage() {
  const { day, moment } = useParams<{ day: string; moment: string }>();
  const shows = DAYS.find(({ id }) => id === day)?.moments.find(
    ({ id }) => id === moment,
  )?.shows;
  if (!shows) notFound();
  return <Screen shows={shows} />;
}
