/**
 * electron-updater for updater.ts alone (loader/register.mjs): an updater that never checks
 * and never installs. The models call the IPC handlers setupUpdater registers; quitting into
 * an install is out of reach of a model.
 */

export default {
  autoUpdater: {
    autoDownload: false,
    on: (): void => undefined,
    checkForUpdates: async (): Promise<void> => undefined,
    quitAndInstall: (): void => undefined,
  },
};
