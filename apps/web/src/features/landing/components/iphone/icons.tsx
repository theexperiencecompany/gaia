/** Stroke icons the chat skins' composers share. */

export function MicIcon({ size = 22 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M19 10V12C19 15.87 15.87 19 12 19M5 10V12C5 15.87 8.13 19 12 19M12 19V22M8 22H16M12 15C10.34 15 9 13.66 9 12V5C9 3.34 10.34 2 12 2C13.66 2 15 3.34 15 5V12C15 13.66 13.66 15 12 15Z" />
    </svg>
  );
}

export function AttachmentIcon({ size = 22 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M21.15 10.9L12.14 19.92C10.09 21.97 6.76 21.97 4.71 19.92C2.66 17.86 2.66 14.54 4.71 12.49L13.73 3.47C15.09 2.11 17.31 2.11 18.68 3.47C20.04 4.84 20.04 7.06 18.68 8.42L10.02 17.09C9.33 17.77 8.22 17.77 7.54 17.09C6.86 16.4 6.86 15.3 7.54 14.61L15.14 7.01" />
    </svg>
  );
}

export function CameraIcon({ size = 22 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M2 8.38C2 8.03 2 7.85 2.01 7.7C2.16 6.28 3.28 5.16 4.7 5.01C4.85 5 5.04 5 5.41 5C5.55 5 5.62 5 5.68 5C6.45 4.95 7.13 4.46 7.41 3.75C7.44 3.69 7.46 3.63 7.5 3.5C7.54 3.37 7.56 3.31 7.59 3.25C7.87 2.54 8.55 2.05 9.32 2C9.38 2 9.45 2 9.58 2H14.42C14.55 2 14.62 2 14.68 2C15.45 2.05 16.13 2.54 16.41 3.25C16.44 3.31 16.46 3.37 16.5 3.5C16.54 3.63 16.56 3.69 16.59 3.75C16.87 4.46 17.55 4.95 18.32 5C18.38 5 18.45 5 18.59 5C18.96 5 19.15 5 19.3 5.01C20.72 5.16 21.84 6.28 21.99 7.7C22 7.85 22 8.03 22 8.38V16.2C22 17.88 22 18.72 21.67 19.36C21.39 19.93 20.93 20.39 20.36 20.67C19.72 21 18.88 21 17.2 21H6.8C5.12 21 4.28 21 3.64 20.67C3.07 20.39 2.61 19.93 2.33 19.36C2 18.72 2 17.88 2 16.2V8.38Z" />
      <path d="M12 16.5C14.21 16.5 16 14.71 16 12.5C16 10.29 14.21 8.5 12 8.5C9.79 8.5 8 10.29 8 12.5C8 14.71 9.79 16.5 12 16.5Z" />
    </svg>
  );
}

export function BackChevron() {
  return (
    <svg width="11" height="19" viewBox="0 0 11 19" aria-hidden="true">
      <path
        d="M9.5 1.5 2 9.5l7.5 8"
        stroke="#1C1C1E"
        strokeWidth="2.4"
        fill="none"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function StickerIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M14 21H8a5 5 0 0 1-5-5V8a5 5 0 0 1 5-5h8a5 5 0 0 1 5 5v6a7 7 0 0 1-7 7Zm0 0v-2a5 5 0 0 1 5-5h2"
        stroke="currentColor"
        strokeWidth="1.9"
        fill="none"
        strokeLinejoin="round"
      />
    </svg>
  );
}
