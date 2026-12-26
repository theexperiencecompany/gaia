/** Say which GAIA account this phone's Apple Account pays for. */
export const sayOtherAccount = (account: string | null): string =>
  account
    ? `This Apple Account already pays for GAIA on another account, ${account}. Sign in with that one to use it.`
    : "This Apple Account already pays for GAIA on another account. Sign in with that one to use it.";
