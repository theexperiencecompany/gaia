let isUnsaved = false;

/**
 * Whether what is on screen belongs to a temporary chat, so nothing of it may be saved on the device.
 * It imports nothing: public pages ask it too, and must not load the chat to do so.
 */
export const unsavedChat = {
  isOpen: () => isUnsaved,
  set: (value: boolean) => {
    isUnsaved = value;
  },
};
