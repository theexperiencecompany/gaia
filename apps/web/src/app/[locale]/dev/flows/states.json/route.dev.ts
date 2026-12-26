import { sizeOf } from "@/features/tasks/dev/flows/layout";
import { CELLS } from "@/features/tasks/dev/flows/states";

/** Every state that has a screen: where its page is, how large, and what is wrong with it. */
export function GET() {
  return Response.json(
    CELLS.flatMap(({ kind, state, verdict, problem, fix, shows }) =>
      shows
        ? [
            {
              kind,
              state,
              verdict,
              problem,
              fix,
              path: `/dev/flows/states/${kind}/${state}`,
              ...sizeOf(shows),
            },
          ]
        : [],
    ),
  );
}
