/** Everything onboarding says on the phone, so any line is changed in one place. A title fits on one line. */
export const WORDS = {
  hello: {
    title: (name: string | undefined) =>
      name ? `Hi ${name}, I'm GAIA` : "Hi, I'm GAIA",
    line: "I do the things you keep putting off.",
    go: "Nice to meet you",
  },
  job: { title: "What do you do?" },
  needs: {
    title: "What's on your plate?",
    go: "Continue",
    count: (picked: number, most: number) => `${picked} of ${most}`,
    full: "Three picked already",
  },
  source: { title: "How did you find me?" },
  inbox: {
    title: "First, your inbox",
    line: "I sort it every morning and draft the replies. Nothing goes out without you.",
    app: "Gmail",
    connect: "Connect",
    connected: "Connected",
    go: "Continue",
    later: "Do this later",
    failed: "Gmail didn't connect. Try once more?",
  },
  customise: {
    title: "Customise me",
    line: "Colours, hats, glasses, eyes.",
    go: "Customise GAIA",
    keep: "Keep the default",
    failed: "Your GAIA wasn't saved. You can change it any time in Settings.",
  },
  reach: {
    title: "Let me keep you posted",
    line: "Only when something is done, due, or needs you.",
    go: "Yes, keep me posted",
    no: "Not now",
  },
  chat: {
    title: "One sec",
    line: "I'm setting up our first chat.",
    slow: "Still on it. Almost there.",
    failed: "That didn't work",
    failedLine: "I couldn't set up our chat. Mind trying again?",
    retry: "Try again",
  },
  saving: {
    title: "One sec",
    line: "I'm saving your answers.",
    failed: "That didn't save",
    failedLine: "Check your connection and try again.",
    retry: "Try again",
  },
  plan: {
    checking: "One sec",
    checkingLine: "I'm checking your plan.",
    failed: "I couldn't check your plan",
    failedLine: "Check your connection and try again.",
    retry: "Try again",
  },
} as const;
