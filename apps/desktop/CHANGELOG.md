# Changelog

## [0.11.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.10.0...desktop-v0.11.0) (2027-01-02)


### Features

* **auth:** GAIA's own login card on the web, shared with the desktop app ([#2771](https://github.com/theexperiencecompany/gaia/issues/2771)) ([5ffafdd](https://github.com/theexperiencecompany/gaia/commit/5ffafdd6c962d66550ad73e16af441e5227e3d25))
* **auth:** GAIA's own login page is the login page, and shows its buttons at once ([#2796](https://github.com/theexperiencecompany/gaia/issues/2796)) ([c396d05](https://github.com/theexperiencecompany/gaia/commit/c396d0563cb38c5feee32e7a726c664f0b482cab))
* **desktop:** choosing your own server happens on GAIA's sign-in card ([#2797](https://github.com/theexperiencecompany/gaia/issues/2797)) ([5bd070c](https://github.com/theexperiencecompany/gaia/commit/5bd070cfa4093add5683fc3e0931342de0d31f11))
* **desktop:** GAIA introduces itself on a Mac, and signs people in itself ([#2758](https://github.com/theexperiencecompany/gaia/issues/2758)) ([bb5d55c](https://github.com/theexperiencecompany/gaia/commit/bb5d55c47304a356f8d72b0801dbab42c82c65a5))
* **desktop:** GAIA is the app icon, and the installer glows ([#2751](https://github.com/theexperiencecompany/gaia/issues/2751)) ([b8b7d6c](https://github.com/theexperiencecompany/gaia/commit/b8b7d6c1cf746dfb572ae5e58e72bdfda9c1a43e))
* **web:** light mode, on colours named by their job ([#2492](https://github.com/theexperiencecompany/gaia/issues/2492)) ([4487de1](https://github.com/theexperiencecompany/gaia/commit/4487de1c8549d904387aab9acf865c23124ae276))


### Bug Fixes

* **auth:** the sign-in card wears GAIA's own typeface again ([#2856](https://github.com/theexperiencecompany/gaia/issues/2856)) ([08eca3b](https://github.com/theexperiencecompany/gaia/commit/08eca3ba46780f974d8807c04d60bb2165028eaa))
* **desktop:** sign-in, updates, pairing and server addresses hold ([#2541](https://github.com/theexperiencecompany/gaia/issues/2541)) ([7876ad0](https://github.com/theexperiencecompany/gaia/commit/7876ad098be4d657571be991f74b6562791bd09a))
* **security:** close an internal-network hole, and clear what fails the SonarCloud gate ([#2628](https://github.com/theexperiencecompany/gaia/issues/2628)) ([5048dbe](https://github.com/theexperiencecompany/gaia/commit/5048dbe50f0d43ed4d99796a8920a39e5a472f26))
* **web:** outside content loads, opens and runs only after a click ([#3025](https://github.com/theexperiencecompany/gaia/issues/3025)) ([0eb6bea](https://github.com/theexperiencecompany/gaia/commit/0eb6bea84b54aaacd7f6918d9132d3bd93e3ffb5))


### Performance Improvements

* **auth:** GAIA's animation player is half the download ([#2827](https://github.com/theexperiencecompany/gaia/issues/2827)) ([0ae908e](https://github.com/theexperiencecompany/gaia/commit/0ae908e1d7da38a579347768af001f774dd84a68))
* **web:** client-only chat switches, Radix/cronstrue/fuse diet, and sub-200 MB dev idle RAM ([#3107](https://github.com/theexperiencecompany/gaia/issues/3107)) ([0357f94](https://github.com/theexperiencecompany/gaia/commit/0357f94a3b9b9b53b94dec596ecfa7dec6c1308d))

## [0.10.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.9.0...desktop-v0.10.0) (2026-12-08)


### Features

* **desktop:** load heygaia.io instead of a bundled web app; working restart-to-update ([#2184](https://github.com/theexperiencecompany/gaia/issues/2184)) ([8dc6b7c](https://github.com/theexperiencecompany/gaia/commit/8dc6b7ccc14934bba3d55b812cb7d41ac18f259c))

## [0.9.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.8.0...desktop-v0.9.0) (2026-12-05)


### Features

* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))


### Bug Fixes

* **deps:** close the open npm Dependabot alerts ([#1630](https://github.com/theexperiencecompany/gaia/issues/1630)) ([7b2c8cd](https://github.com/theexperiencecompany/gaia/commit/7b2c8cdfb6e9b7553ea0d025a139368a46a30b53))

## [0.8.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.7.1...desktop-v0.8.0) (2026-10-26)


### Features

* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* **selfhost:** one-command self-hosting with a single AI key ([#1361](https://github.com/theexperiencecompany/gaia/issues/1361)) ([ef01b95](https://github.com/theexperiencecompany/gaia/commit/ef01b95063edeb9f4534557cfe8d893e704c7a79))
* **ts:** make tsrs the repo's TypeScript compiler ([#1454](https://github.com/theexperiencecompany/gaia/issues/1454)) ([649279b](https://github.com/theexperiencecompany/gaia/commit/649279b386762a5c46a0a0e1cac863ee376e07ad))


### Bug Fixes

* clear SonarCloud quality-gate bugs, vulnerabilities and hotspots ([#1266](https://github.com/theexperiencecompany/gaia/issues/1266)) ([318ec5e](https://github.com/theexperiencecompany/gaia/commit/318ec5ea6c1334a2bb333a459707be4a8080136e))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))

## [0.7.1](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.7.0...desktop-v0.7.1) (2026-09-14)


### Bug Fixes

* **desktop:** repair splash, window lifecycle and next-server prepare ([#1222](https://github.com/theexperiencecompany/gaia/issues/1222)) ([b677ec0](https://github.com/theexperiencecompany/gaia/commit/b677ec05af08f5f246ebff7d233e6a1eeec70afe))

## [0.7.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.6.0...desktop-v0.7.0) (2026-09-13)


### Features

* expose custom and device-hosted MCP servers to the agent from chat ([#1208](https://github.com/theexperiencecompany/gaia/issues/1208)) ([9e97335](https://github.com/theexperiencecompany/gaia/commit/9e973359c2da0ec143f23d35daefd65fbb6aa334))

## [0.6.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.5.0...desktop-v0.6.0) (2026-08-25)


### Features

* **devx:** ci:local, ci:remote, pr:comments — agent-legible shipping gates ([#1093](https://github.com/theexperiencecompany/gaia/issues/1093)) ([efd45e0](https://github.com/theexperiencecompany/gaia/commit/efd45e0960831e5e729703f6d891ddddda9679c4))
* Extract PDF/DOCX/XLSX/PPTX/CSV locally via anydoc + pdf-inspector ([#890](https://github.com/theexperiencecompany/gaia/issues/890)) ([e6c71c4](https://github.com/theexperiencecompany/gaia/commit/e6c71c4285347c134a5db6857cb46926033e97c6))
* **gmail:** inbox summary tool, body normalization, and agent docs ([#783](https://github.com/theexperiencecompany/gaia/issues/783)) ([0edf4a4](https://github.com/theexperiencecompany/gaia/commit/0edf4a4e9e705e337d52cb6502c184da4d3d1144))


### Bug Fixes

* **api:** drop removed ast aliases so config schema dump works on Python 3.12+ ([#878](https://github.com/theexperiencecompany/gaia/issues/878)) ([beebc92](https://github.com/theexperiencecompany/gaia/commit/beebc92c7b97487dcbc8ff5004932c43b3e45281))
* **quality:** repair lint errors blocking the PR quality gate ([#870](https://github.com/theexperiencecompany/gaia/issues/870)) ([d4b5605](https://github.com/theexperiencecompany/gaia/commit/d4b56055eb6e3e938f2dd2e85ba36c28f7d2bdce))
* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))
* **security:** remediate audited SSRF/IDOR/auth/webhook findings across the monorepo ([#848](https://github.com/theexperiencecompany/gaia/issues/848)) ([13f36fc](https://github.com/theexperiencecompany/gaia/commit/13f36fc07485d47b99f68d9e9e8b291d6aa1101c))

## [0.5.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.4.0...desktop-v0.5.0) (2026-07-03)


### Features

* **logging:** greppable subsystem prefixes + structured wide events ([#815](https://github.com/theexperiencecompany/gaia/issues/815)) ([b4fca50](https://github.com/theexperiencecompany/gaia/commit/b4fca508e9a0bcb559c89d1d57bafde82b04e3f2))

## [0.4.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.3.0...desktop-v0.4.0) (2026-06-21)


### Features

* **desktop:** Hey GAIA wake word + Siri-style assistant popup ([#746](https://github.com/theexperiencecompany/gaia/issues/746)) ([89f97e5](https://github.com/theexperiencecompany/gaia/commit/89f97e55b2b06316b0bc2d7bbffe7295e4b1b4bb))


### Bug Fixes

* address CodeRabbit & SonarQube feedback on develop (PR [#774](https://github.com/theexperiencecompany/gaia/issues/774)) ([#785](https://github.com/theexperiencecompany/gaia/issues/785)) ([397cbe2](https://github.com/theexperiencecompany/gaia/commit/397cbe2bf7da081b090550a4fcfe5a834cfbe762))

## [0.3.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.2.0...desktop-v0.3.0) (2026-04-05)


### Features

* added support for artifacts ([#547](https://github.com/theexperiencecompany/gaia/issues/547)) ([bf95597](https://github.com/theexperiencecompany/gaia/commit/bf95597efedb2ab1dd9f87ee9d5c9e4df13aaaff))
* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))


### Bug Fixes

* **ci:** enhance release workflows to preserve latest desktop release; update package.json for electron-builder to prevent auto-publishing ([c875193](https://github.com/theexperiencecompany/gaia/commit/c875193342cd7ba103b73663c4c6d63e466e212f))
* update getServerUrl to handle non-packaged app environment ([4ef68f9](https://github.com/theexperiencecompany/gaia/commit/4ef68f94f55c8c1bf6771c8ff5375cec825786e9))


### Performance Improvements

* remove barrel exports for faster HMR and build times ([#569](https://github.com/theexperiencecompany/gaia/issues/569)) ([70388ff](https://github.com/theexperiencecompany/gaia/commit/70388ffb681f6910e11dfae8d005825ceee4285e))

## [0.2.0](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.1.1...desktop-v0.2.0) (2026-02-27)


### Features

* enhance workflow creation and update error handling, improve protocol registration, and add auth redirecting support ([ca47821](https://github.com/theexperiencecompany/gaia/commit/ca47821533ff0046af48ea776dc55776eca69e28))
* Revamp desktop application startup with deep linking, splash screen, auto-updater, and modular window management. ([4a5687c](https://github.com/theexperiencecompany/gaia/commit/4a5687c5855e0a6dd5a9281b1bc98fcdef8850a9))
* Revamp desktop application with deep linking, splash screen, and modular window management ([#520](https://github.com/theexperiencecompany/gaia/issues/520)) ([78882df](https://github.com/theexperiencecompany/gaia/commit/78882df035643bea672b14eefc0113cfcc7f1df3))


### Bug Fixes

* enhance desktop server shutdown reliability, update splash screen appearance, and refine login UI styling. ([6934f06](https://github.com/theexperiencecompany/gaia/commit/6934f06586269a5ab4b64101977fd79513d876f1))
* replace execSync with spawnSync for safer protocol registration on Linux ([38d0a63](https://github.com/theexperiencecompany/gaia/commit/38d0a63bd062f323e91400b0d380a96e2dec4249))
* update package dependencies and add new cloudflare config files ([#507](https://github.com/theexperiencecompany/gaia/issues/507)) ([ae0fccd](https://github.com/theexperiencecompany/gaia/commit/ae0fccd9853ad0582b491e9a2f5d5f6e06faa136))
* update package dependencies and add new cloudflare configuration files ([7ff4a3c](https://github.com/theexperiencecompany/gaia/commit/7ff4a3c1b189ff59573928d94925afeb1a761214))

## [0.1.1](https://github.com/theexperiencecompany/gaia/compare/desktop-v0.1.0...desktop-v0.1.1) (2026-02-16)


### Bug Fixes

* Update desktop release workflow to handle desktop-v tags and adjust version extraction logic ([#470](https://github.com/theexperiencecompany/gaia/issues/470)) ([eabe60b](https://github.com/theexperiencecompany/gaia/commit/eabe60b4ff37c5b8c7a7f455f521c70e11ad05a4))

## [0.11.0](https://github.com/theexperiencecompany/gaia/compare/v0.1.0...v0.11.0) (2025-12-19)


### release

* v0.11.0 - New Monorepo setup using NX, Beta Desktop & Mobile app setup, Voice Mode etc ([#378](https://github.com/theexperiencecompany/gaia/issues/378)) ([8e72443](https://github.com/theexperiencecompany/gaia/commit/8e72443a1f56edf8e864cd0258ba26f03c81ddc1))


### Features

* **mobile:** Setup NativeWindCSS and reusable components ([#380](https://github.com/theexperiencecompany/gaia/issues/380)) ([80d995e](https://github.com/theexperiencecompany/gaia/commit/80d995ef423773e31530fa8fe6178a39db1fde78))
* Setup a monorepo with apps/ directory structure using NX ([#369](https://github.com/theexperiencecompany/gaia/issues/369)) ([230ecb9](https://github.com/theexperiencecompany/gaia/commit/230ecb9611b4fbc16b676010aa831c1a38d0f71e))


### Bug Fixes

* standardize quotes in pnpm-workspace.yaml for consistency and formatting ([fd10238](https://github.com/theexperiencecompany/gaia/commit/fd102387491d1747b55968d1648a0ae1a15f3dd9))


### Miscellaneous Chores

* release 0.5.1 ([a011469](https://github.com/theexperiencecompany/gaia/commit/a011469403974c3e0dc3e19fb39a6c6e8e6e9647))
