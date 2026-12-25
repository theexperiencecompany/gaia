import { normalizeOrigin } from "./constants";
import { currentSession, useSessionStore } from "./session";

const address = process.env.EXPO_PUBLIC_TEST_SERVER_URL;

/** The server GAIA Dev's test people live on; null in the app people install, and where none is named. */
export const TEST_ORIGIN = __DEV__ && address ? normalizeOrigin(address) : null;

/** Whether the signed-in person is a made-up one, whose purchases go to the pretend store. */
export const isTestPerson = (): boolean =>
  TEST_ORIGIN !== null && currentSession()?.origin === TEST_ORIGIN;

export const useIsTestPerson = (): boolean =>
  useSessionStore(
    ({ session }) => TEST_ORIGIN !== null && session?.origin === TEST_ORIGIN,
  );
