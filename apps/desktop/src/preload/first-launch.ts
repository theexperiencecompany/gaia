/**
 * Preload for the first-launch window: the few things its page may ask for.
 *
 * @module preload/first-launch
 */

import { contextBridge, ipcRenderer } from "electron";
import { FIRST_LAUNCH_IPC, type FirstLaunchApi } from "../first-launch-api";

const api: FirstLaunchApi = {
  getWallpaper: () => ipcRenderer.invoke(FIRST_LAUNCH_IPC.wallpaper),
  getPointer: () => ipcRenderer.invoke(FIRST_LAUNCH_IPC.pointer),
  ready: () => ipcRenderer.send(FIRST_LAUNCH_IPC.ready),
  sendCode: (email) => ipcRenderer.invoke(FIRST_LAUNCH_IPC.sendCode, email),
  checkCode: (email, code) =>
    ipcRenderer.invoke(FIRST_LAUNCH_IPC.checkCode, email, code),
  signInWithGoogle: () => ipcRenderer.send(FIRST_LAUNCH_IPC.google),
  onSignedIn: (listener) => {
    ipcRenderer.on(FIRST_LAUNCH_IPC.signedIn, () => listener());
  },
  openPage: (page) => ipcRenderer.send(FIRST_LAUNCH_IPC.openPage, page),
  connectServer: (address) =>
    ipcRenderer.invoke(FIRST_LAUNCH_IPC.connectServer, address),
  skip: () => ipcRenderer.send(FIRST_LAUNCH_IPC.skip),
  fail: () => ipcRenderer.send(FIRST_LAUNCH_IPC.fail),
  getHome: () => ipcRenderer.invoke(FIRST_LAUNCH_IPC.home),
  finish: () => ipcRenderer.send(FIRST_LAUNCH_IPC.finish),
};

contextBridge.exposeInMainWorld("firstLaunch", api);
