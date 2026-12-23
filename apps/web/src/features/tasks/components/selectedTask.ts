import { createContext } from "react";

/** The id of the task open in the sidebar, so its row can show as selected. */
export const SelectedTask = createContext<string | undefined>(undefined);
