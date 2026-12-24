type Listener = (event: { endCoordinates: { height: number } }) => void;

const HEIGHT = 336;
const RISES_MS = 250;
let rising: ReturnType<typeof setTimeout> | undefined;
const listeners = new Map<string, Set<Listener>>();
/** Native news reaches JavaScript a moment later, in the order it happened. */
const emit = (event: string, height: number) => {
  setTimeout(() => {
    for (const listener of [...(listeners.get(event) ?? [])])
      listener({ endCoordinates: { height } });
  }, 1);
};

const arrive = () => {
  clearTimeout(rising);
  rising = undefined;
  emit("keyboardDidShow", HEIGHT);
};

/** iOS's keyboard. Whether it comes when an input asks is up to the test. */
export const keyboard = {
  comesWhenAsked: false,
  isUp: false,
  addListener: (event: string, listener: Listener) => {
    const known = listeners.get(event) ?? new Set<Listener>();
    listeners.set(event, known.add(listener));
    return { remove: () => known.delete(listener) };
  },
  ask: () => {
    if (!keyboard.comesWhenAsked || keyboard.isUp) return;
    keyboard.isUp = true;
    emit("keyboardWillShow", HEIGHT);
    rising = setTimeout(arrive, RISES_MS);
  },
  dismiss: () => {
    if (!keyboard.isUp) return;
    keyboard.isUp = false;
    // Sent back halfway up, iOS still says it has shown before it says it hides.
    if (rising) arrive();
    emit("keyboardWillHide", 0);
    emit("keyboardDidHide", 0);
  },
};
