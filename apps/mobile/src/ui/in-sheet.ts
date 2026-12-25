import { createContext } from "react";

/** True inside a sheet, whose light colour is a card's own: a card on it takes the raised one to be seen. */
export const InSheet = createContext(false);
