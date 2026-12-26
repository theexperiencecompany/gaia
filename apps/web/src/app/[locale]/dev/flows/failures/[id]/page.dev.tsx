"use client";

import { notFound, useParams } from "next/navigation";

import { FAILURES } from "@/features/tasks/dev/flows/failures";
import { StateScreen } from "@/features/tasks/dev/flows/StateScreen";

/** One way a task can go wrong, by itself, in our own screens. */
export default function FailurePage() {
  const { id } = useParams<{ id: string }>();
  const shows = FAILURES[id];
  if (!shows) notFound();
  return <StateScreen shows={shows} />;
}
