import { DAYS } from "@/features/tasks/dev/flows/days";
import { sizeOf } from "@/features/tasks/dev/flows/layout";

/** Every moment that shows a screen: where its page is, how large, and what it is about. */
export function GET() {
  return Response.json(
    DAYS.flatMap(({ id: day, person, moments }) =>
      moments.flatMap((moment) =>
        moment.shows
          ? [
              {
                day,
                person,
                moment: moment.id,
                at: moment.at,
                happens: moment.happens,
                path: `/dev/flows/${day}/${moment.id}`,
                ...sizeOf(moment.shows),
              },
            ]
          : [],
      ),
    ),
  );
}
