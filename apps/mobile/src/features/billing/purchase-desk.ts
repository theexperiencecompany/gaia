import { createContext, useContext } from "react";
import { purchaseDesk } from "./purchases";

/** Where the plan screens buy: this phone's one desk, except in a preview. */
export const PurchaseDeskContext = createContext(purchaseDesk);
export const usePurchaseDesk = () => useContext(PurchaseDeskContext);
