# Changelog

## [0.10.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.9.0...cli-v0.10.0) (2027-01-02)


### Features

* **account:** erasing an account is one retryable operation, not a script ([#2659](https://github.com/theexperiencecompany/gaia/issues/2659)) ([7607164](https://github.com/theexperiencecompany/gaia/commit/76071648f1fda0429e5d2758a7db5aeea21cdc18))
* **bots:** bots read what they owe from Postgres, not RabbitMQ ([#3060](https://github.com/theexperiencecompany/gaia/issues/3060)) ([f5d2fd3](https://github.com/theexperiencecompany/gaia/commit/f5d2fd38ff0469378d2c06d5b482ce4518314863))
* **connectors:** connect any CLI, REST API or SDK as an integration, on Cloud and self-host ([#2036](https://github.com/theexperiencecompany/gaia/issues/2036)) ([d297804](https://github.com/theexperiencecompany/gaia/commit/d29780420b17fa3169cb9e21fa4a3423097013cd))


### Bug Fixes

* **auth:** check who finishes a connection, link or first signup ([#3030](https://github.com/theexperiencecompany/gaia/issues/3030)) ([26b54f1](https://github.com/theexperiencecompany/gaia/commit/26b54f1d970119de4ad1f3c9648a6eec31b27e7f))
* **deploy:** a deploy no longer cuts off chats and background work ([#2971](https://github.com/theexperiencecompany/gaia/issues/2971)) ([2562a85](https://github.com/theexperiencecompany/gaia/commit/2562a852cdf0af9bbc2997b9be7597daa017be32))
* **selfhost-e2e:** never overwrite the developer's ~/.gaia/config.json ([#2461](https://github.com/theexperiencecompany/gaia/issues/2461)) ([73631b0](https://github.com/theexperiencecompany/gaia/commit/73631b0247b440a87a994f6a224e870fe4ccc835))
* **selfhost-e2e:** start the stub on macOS and run the lane locally ([#2462](https://github.com/theexperiencecompany/gaia/issues/2462)) ([88991c3](https://github.com/theexperiencecompany/gaia/commit/88991c3d71f323a34e38d1f3a5eefbb91ad7b61d))


### Performance Improvements

* **ci:** image builds reuse the published build cache ([#2501](https://github.com/theexperiencecompany/gaia/issues/2501)) ([926b105](https://github.com/theexperiencecompany/gaia/commit/926b1052661ac77f716b74fdad53c02e611a9e75))
* **ci:** parallelize typed-boundaries/dead-code/ignore-staleness, reuse single DB migration, and fix web-screens API build ([#2964](https://github.com/theexperiencecompany/gaia/issues/2964)) ([6193ce6](https://github.com/theexperiencecompany/gaia/commit/6193ce6396b5ba9377501589b52f24463747ad55))
* **selfhost:** gaia up and its test finish sooner ([#2551](https://github.com/theexperiencecompany/gaia/issues/2551)) ([07c54f0](https://github.com/theexperiencecompany/gaia/commit/07c54f09ca58badc886597d653cc9281ae468125))
* **selfhost:** the first code run no longer waits, and a source build makes each image once ([#2593](https://github.com/theexperiencecompany/gaia/issues/2593)) ([8d0afd6](https://github.com/theexperiencecompany/gaia/commit/8d0afd6ced094d2eb885618ce1368e5743777c03))
* **web:** client-only chat switches, Radix/cronstrue/fuse diet, and sub-200 MB dev idle RAM ([#3107](https://github.com/theexperiencecompany/gaia/issues/3107)) ([0357f94](https://github.com/theexperiencecompany/gaia/commit/0357f94a3b9b9b53b94dec596ecfa7dec6c1308d))
* **web:** optimize navigation, interactions, bundles, and local dev RAM/CPU ([#3105](https://github.com/theexperiencecompany/gaia/issues/3105)) ([29d7a68](https://github.com/theexperiencecompany/gaia/commit/29d7a68e08a1f94ee8e57c24464331c6dfa6a384))

## [0.9.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.8.0...cli-v0.9.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* CHROMADB_HOST, CHROMADB_PORT and GAIA_CHROMA_COLLECTION_SUFFIX are gone and the chromadb compose service is removed. A self-host install that has not run CLI 0.8.0 must update through CLI 0.8.0 first: that release copies conversation chunks out of ChromaDB, and this one refuses to start until it has. Keep the gaia-selfhost_chroma_data volume until then; after that it is orphaned and can be deleted.

### Features

* **browser:** the executor drives the browser itself; delete the Browser-Use job path ([#2088](https://github.com/theexperiencecompany/gaia/issues/2088)) ([08d7297](https://github.com/theexperiencecompany/gaia/commit/08d72977cf639a2f8678340bbd45de6ed2bf0a96))
* remove ChromaDB ([b5e92d3](https://github.com/theexperiencecompany/gaia/commit/b5e92d357734ef6522bd7750fc77089878d6f1e2))


### Bug Fixes

* **api:** refuse to boot without the browser takeover secret; approval card names the real reason ([#2136](https://github.com/theexperiencecompany/gaia/issues/2136)) ([403ba3b](https://github.com/theexperiencecompany/gaia/commit/403ba3b421e0707c7bbcd561227b5dd8f2e1c117))

## [0.8.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.7.0...cli-v0.8.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119))

### Features

* **briefing:** daily and weekly briefs, heygaia.link sharing, and OpenUI artifacts ([#1853](https://github.com/theexperiencecompany/gaia/issues/1853)) ([b0c7d7c](https://github.com/theexperiencecompany/gaia/commit/b0c7d7c38edec5d4d4e7a1b497b792efe5b925ec))
* **ci:** nx decides what CI runs; stop the self-made flakes and silent passes ([#1569](https://github.com/theexperiencecompany/gaia/issues/1569)) ([c722c9c](https://github.com/theexperiencecompany/gaia/commit/c722c9c021df2a050773dfe34cb2d9040bed2aeb))
* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))
* **infra:** ship gaia-postgres, Postgres 18 alpine with pgvector ([#2121](https://github.com/theexperiencecompany/gaia/issues/2121)) ([40fee51](https://github.com/theexperiencecompany/gaia/commit/40fee51cdf48b29c4401bd19e38f6809807f45c6))
* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119)) ([ab81e02](https://github.com/theexperiencecompany/gaia/commit/ab81e0251c4d6b95b10d2d19a60f612f4c2c8ed6))


### Bug Fixes

* **cli:** verify GAIA answers before pairing a device ([#1856](https://github.com/theexperiencecompany/gaia/issues/1856)) ([62c4429](https://github.com/theexperiencecompany/gaia/commit/62c442944677644a9a48f63a1b98fb621e316956))
* **cli:** verify GAIA answers before pairing this device ([62c4429](https://github.com/theexperiencecompany/gaia/commit/62c442944677644a9a48f63a1b98fb621e316956))
* **deps:** close the open npm Dependabot alerts ([#1630](https://github.com/theexperiencecompany/gaia/issues/1630)) ([7b2c8cd](https://github.com/theexperiencecompany/gaia/commit/7b2c8cdfb6e9b7553ea0d025a139368a46a30b53))
* **seo:** full-crawl Links and URL Structure to 100, family pages ship half the CSS ([#1797](https://github.com/theexperiencecompany/gaia/issues/1797)) ([dad3377](https://github.com/theexperiencecompany/gaia/commit/dad3377db52ed03387c354463b07094c22c7f935))
* **web:** rebuild public pages the moment a published integration or workflow changes ([#1937](https://github.com/theexperiencecompany/gaia/issues/1937)) ([0d88b89](https://github.com/theexperiencecompany/gaia/commit/0d88b89feec14b2c66a9321da614ce353e004dc4))


### Performance Improvements

* **ci:** self-host e2e runs only when the change reaches the self-host stack ([#1900](https://github.com/theexperiencecompany/gaia/issues/1900)) ([a94e063](https://github.com/theexperiencecompany/gaia/commit/a94e06334391e548a837c4c6361e02c8de16206e))

## [0.7.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.6.0...cli-v0.7.0) (2026-10-26)


### Features

* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* **browser:** agentic web browsing with Jev and Browser-Use, Chrome by default and Obscura opt-in ([#876](https://github.com/theexperiencecompany/gaia/issues/876)) ([97d85d3](https://github.com/theexperiencecompany/gaia/commit/97d85d326c2732a629a65852781512d9baa0c106))
* **cli:** a quiet installer that ends with the one command to run next ([#1421](https://github.com/theexperiencecompany/gaia/issues/1421)) ([6e70c72](https://github.com/theexperiencecompany/gaia/commit/6e70c729a4624ed6b85241145d3c0758b6766027))
* **cli:** install the beta CLI channel with GAIA_CHANNEL=beta ([#1417](https://github.com/theexperiencecompany/gaia/issues/1417)) ([087fe7b](https://github.com/theexperiencecompany/gaia/commit/087fe7b5cb0456d2314aa65bfac2de9e5815cc0c))
* **cli:** the installer shows each slow step live, with its progress and time ([#1429](https://github.com/theexperiencecompany/gaia/issues/1429)) ([58e3fed](https://github.com/theexperiencecompany/gaia/commit/58e3fedbe2149028394f5c6c4774551a0b7cd9bd))
* **selfhost:** one-command self-hosting with a single AI key ([#1361](https://github.com/theexperiencecompany/gaia/issues/1361)) ([ef01b95](https://github.com/theexperiencecompany/gaia/commit/ef01b95063edeb9f4534557cfe8d893e704c7a79))
* **ts:** make tsrs the repo's TypeScript compiler ([#1454](https://github.com/theexperiencecompany/gaia/issues/1454)) ([649279b](https://github.com/theexperiencecompany/gaia/commit/649279b386762a5c46a0a0e1cac863ee376e07ad))


### Bug Fixes

* **ci:** bump uv to 0.12.23 and simple-git to the patched major ([#1482](https://github.com/theexperiencecompany/gaia/issues/1482)) ([efc50b0](https://github.com/theexperiencecompany/gaia/commit/efc50b0b848760d1d1755d4c476bac8ce6f99d08))
* clear SonarCloud quality-gate bugs, vulnerabilities and hotspots ([#1266](https://github.com/theexperiencecompany/gaia/issues/1266)) ([318ec5e](https://github.com/theexperiencecompany/gaia/commit/318ec5ea6c1334a2bb333a459707be4a8080136e))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))

## [0.6.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.5.0...cli-v0.6.0) (2026-09-13)


### Features

* **ci:** run CI on the home server with GitHub fallback; move sensitive infra to a private repo ([#1131](https://github.com/theexperiencecompany/gaia/issues/1131)) ([f38a9e6](https://github.com/theexperiencecompany/gaia/commit/f38a9e6c06b3f5e1cd6555c4bea82531f5d2ddca))
* expose custom and device-hosted MCP servers to the agent from chat ([#1208](https://github.com/theexperiencecompany/gaia/issues/1208)) ([9e97335](https://github.com/theexperiencecompany/gaia/commit/9e973359c2da0ec143f23d35daefd65fbb6aa334))

## [0.5.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.4.0...cli-v0.5.0) (2026-08-25)


### Features

* **cli:** ship gaia bridge inside the published CLI and rework the device pairing page ([#1069](https://github.com/theexperiencecompany/gaia/issues/1069)) ([1038371](https://github.com/theexperiencecompany/gaia/commit/103837155f128aa8033e078a12981cc66ab5690b))
* Extract PDF/DOCX/XLSX/PPTX/CSV locally via anydoc + pdf-inspector ([#890](https://github.com/theexperiencecompany/gaia/issues/890)) ([e6c71c4](https://github.com/theexperiencecompany/gaia/commit/e6c71c4285347c134a5db6857cb46926033e97c6))
* **gmail:** inbox summary tool, body normalization, and agent docs ([#783](https://github.com/theexperiencecompany/gaia/issues/783)) ([0edf4a4](https://github.com/theexperiencecompany/gaia/commit/0edf4a4e9e705e337d52cb6502c184da4d3d1144))
* **observability:** wide-event enforcement across all surfaces — evlog gates, Babel bots scanner, min-score rework, gate simplification ([#884](https://github.com/theexperiencecompany/gaia/issues/884)) ([5040dca](https://github.com/theexperiencecompany/gaia/commit/5040dca5373f11f28394d234469e4d1c3cd6fb45))


### Bug Fixes

* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))

## [0.4.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.3.1...cli-v0.4.0) (2026-06-14)


### Features

* custom local memory engine replacing mem0 ([#750](https://github.com/theexperiencecompany/gaia/issues/750)) ([11948ea](https://github.com/theexperiencecompany/gaia/commit/11948eacbf4fe9115e058ef13aef0e2fb5ef19cd))

## [0.3.1](https://github.com/theexperiencecompany/gaia/compare/cli-v0.3.0...cli-v0.3.1) (2026-06-12)


### Bug Fixes

* **cli:** self-host & non-TTY fixes from end-to-end VM testing ([#691](https://github.com/theexperiencecompany/gaia/issues/691)) ([d2c71d9](https://github.com/theexperiencecompany/gaia/commit/d2c71d916eb9ca9fae03170b829daaa09f232b01))

## [0.3.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.2.1...cli-v0.3.0) (2026-04-05)


### Features

* **analytics:** add PostHog analytics to bots ([#599](https://github.com/theexperiencecompany/gaia/issues/599)) ([af894bf](https://github.com/theexperiencecompany/gaia/commit/af894bfe8a1bdeacbb99c6ccea487d3b8ac14554))
* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))


### Performance Improvements

* remove barrel exports for faster HMR and build times ([#569](https://github.com/theexperiencecompany/gaia/issues/569)) ([70388ff](https://github.com/theexperiencecompany/gaia/commit/70388ffb681f6910e11dfae8d005825ceee4285e))

## [0.2.1](https://github.com/theexperiencecompany/gaia/compare/cli-v0.2.0...cli-v0.2.1) (2026-02-27)


### Bug Fixes

* update package dependencies and add new cloudflare config files ([#507](https://github.com/theexperiencecompany/gaia/issues/507)) ([ae0fccd](https://github.com/theexperiencecompany/gaia/commit/ae0fccd9853ad0582b491e9a2f5d5f6e06faa136))
* update package dependencies and add new cloudflare configuration files ([7ff4a3c](https://github.com/theexperiencecompany/gaia/commit/7ff4a3c1b189ff59573928d94925afeb1a761214))

## [0.2.0](https://github.com/theexperiencecompany/gaia/compare/cli-v0.1.15...cli-v0.2.0) (2026-02-23)


### Features

* Add `--branch` option to the `init` command for specifying the Git branch to clone. ([5b04594](https://github.com/theexperiencecompany/gaia/commit/5b0459491285cc2f71bba591a95dab956e4a4b3f))
* Add Bots, CLI, Added skills in codebase ([#487](https://github.com/theexperiencecompany/gaia/issues/487)) ([206675b](https://github.com/theexperiencecompany/gaia/commit/206675bf79e41da50e9f1870e854783a22dee785))
* add logging functionality to service start flow and UI display ([f2dc69a](https://github.com/theexperiencecompany/gaia/commit/f2dc69aac558b5a261a8ace62b5d012abe748737))
* basic support for cli ([71414e8](https://github.com/theexperiencecompany/gaia/commit/71414e86a85967eebbe20886d6b36f558c6ea0e6))
* CLI (Command LIne Interface) to make it easy to self-host and contribute ([#431](https://github.com/theexperiencecompany/gaia/issues/431)) ([c6772df](https://github.com/theexperiencecompany/gaia/commit/c6772dfd60f1e60e7d559638ff133d40b3a65909))
* **cli:** add status and stop commands with UI integration ([547ba8a](https://github.com/theexperiencecompany/gaia/commit/547ba8a99a36e44c71544b221a989e706899c434))
* **cli:** enhance initialization flow with new steps and improved state management ([24c8d53](https://github.com/theexperiencecompany/gaia/commit/24c8d53352534ba8a4713adeb2c642b411f14d79))
* enhance CLI initialization flow with logging and Docker support; add Docker build workflow ([d6e2e05](https://github.com/theexperiencecompany/gaia/commit/d6e2e0572558a3203388ee832332f14a2ad6430b))
* Enhance CLI initialization with port checks, earlier tool installation, detailed logging, explicit self-host startup, and post-start health verification. ([de1a2b3](https://github.com/theexperiencecompany/gaia/commit/de1a2b3aac0e99781d7a9ed8715c610c063e1097))
* enhance CLI publish workflow and state management with throttling ([0efd309](https://github.com/theexperiencecompany/gaia/commit/0efd309181b7835d694e179599c48fc9bf156d4b))
* enhance Docker prerequisite checks with detailed error messages ([d84fd33](https://github.com/theexperiencecompany/gaia/commit/d84fd33a931dc3caec916d98de15a80bd3f32b1c))
* enhance environment setup and error handling ([7be7a71](https://github.com/theexperiencecompany/gaia/commit/7be7a71da4bdb61c664f62b6c373ca34e995b23d))
* enhance repository setup with detailed cloning progress and phases ([7598810](https://github.com/theexperiencecompany/gaia/commit/759881009feb4b67a1319a830891732c6ba92966))
* fix CLI docs, install script, and port conflict handling ([243727c](https://github.com/theexperiencecompany/gaia/commit/243727c1bb18493223cec0e773116950bef5e464))
* Introduce a dedicated CLI installation page and migrate CLI packaging from Bun to npm. ([934f9e2](https://github.com/theexperiencecompany/gaia/commit/934f9e2d34dfa6037770b61f0153ec6a938ac257))
* overhaul CLI UX — reorder init flow, simplify UI, deduplicate components ([65edace](https://github.com/theexperiencecompany/gaia/commit/65edaceef22559887a8bda56f2afd5de1bcf5470))
* Prioritize CLI setup in documentation and update core configurations and scripts. ([3e116d9](https://github.com/theexperiencecompany/gaia/commit/3e116d91f241865ee8227c71a5f9c565b0f8bb7c))
* Remove interactive service startup and health check, providing manual instructions for starting GAIA. ([e55c696](https://github.com/theexperiencecompany/gaia/commit/e55c696de0f7245fff2473b690811ba6ae21d203))
* update API base URL and WebSocket handling ([1db7fbe](https://github.com/theexperiencecompany/gaia/commit/1db7fbe4a75216e411b3936ef0ad0f8fabaa0a82))
* update CLI version to 0.1.1 and add new scripts for type checking, linting, and formatting ([233a3d3](https://github.com/theexperiencecompany/gaia/commit/233a3d34b3a68099d63484920b9b947856892a22))
* update CLI version to 0.1.4 in manifest and package.json ([51c36e6](https://github.com/theexperiencecompany/gaia/commit/51c36e6aae86e9e55825ce9a8ef4f0a26402f94c))
* update CLI version to 0.1.8 and enhance setup flows with exit prompts and environment setup feedback ([e0b85ce](https://github.com/theexperiencecompany/gaia/commit/e0b85ce994ae47f817d295b6771f9ff57bb8cdca))
* update CLI version to 0.1.9, enhance setup flow with existing repo handling and configuration management ([8de4019](https://github.com/theexperiencecompany/gaia/commit/8de401955e0fae546b3aabc0373086a99b9a1ec1))
* update Docker configurations and CLI commands for improved service management ([9ed98cd](https://github.com/theexperiencecompany/gaia/commit/9ed98cd6aa325507b075059d3ccf912117b25ce9))


### Bug Fixes

* bigtext not showing properly in commands ([9618cf8](https://github.com/theexperiencecompany/gaia/commit/9618cf8a46647f76b3d8d6a9de11433715693877))
* **cli:** add optional timeout to waitForInput to prevent infinite hang ([17dec1b](https://github.com/theexperiencecompany/gaia/commit/17dec1befc027e6b6f74f3ad12236443b3c5d29e))
* **cli:** add SIGINT/SIGTERM handlers for graceful shutdown in all commands ([a7387d1](https://github.com/theexperiencecompany/gaia/commit/a7387d1ec6bd83be7b2c9a178f2ad2eac5d36c6e))
* **cli:** bump version to 0.1.14 ([78eb6aa](https://github.com/theexperiencecompany/gaia/commit/78eb6aa3145f38e3a8bffcd70ce185190c3e1be0))
* **cli:** bump version to 0.1.15 ([0897ce0](https://github.com/theexperiencecompany/gaia/commit/0897ce018366e71962fb04d7c5d3a571b5982941))
* **cli:** comprehensive audit fixes for all critical and significant issues ([a1e4fda](https://github.com/theexperiencecompany/gaia/commit/a1e4fda41a2abf99a129640bd34284a836856ac5))
* **cli:** enhance documentation with upgrade and uninstall instructions, add options for commands ([5b0a5ca](https://github.com/theexperiencecompany/gaia/commit/5b0a5ca5495d535a5689f13500c00bbf4deba205))
* **cli:** extract log buffer sizes to shared constant to reduce memory pressure ([29975c7](https://github.com/theexperiencecompany/gaia/commit/29975c79318a313f31fd2de8cb8f59ffb268e8ee))
* **cli:** improve LogWindow React key stability to reduce unnecessary re-renders ([fed5702](https://github.com/theexperiencecompany/gaia/commit/fed57024f2f6b484afd555404f43307aa4ca70eb))
* **cli:** reset isRefreshing when service data updates, not just on step change ([19f9206](https://github.com/theexperiencecompany/gaia/commit/19f92061d9edf262db0ff65e7face5abc66261e7))
* **cli:** use CLI_VERSION in developer mode writeConfig, handle rmSync failure, surface pull error reason ([3224f9e](https://github.com/theexperiencecompany/gaia/commit/3224f9e519b7ef08aac3094b4c45e7d65ee359eb))
* **cli:** validate port numbers are within valid range 1-65535 ([5377408](https://github.com/theexperiencecompany/gaia/commit/537740859e099bb177827b1b4747b80c6b21de79))
* improve error handling and variable naming in TelegramChannelAdapter ([c623f5f](https://github.com/theexperiencecompany/gaia/commit/c623f5f3f68c0c8bcdb5c3dd0c5df333c463f1aa))
* minor cli improvements ([#495](https://github.com/theexperiencecompany/gaia/issues/495)) ([9d47723](https://github.com/theexperiencecompany/gaia/commit/9d47723e8fa87f3d5cbffc3f6b596021ce6a5648))
* remove default --build from docker start, add multi-PM PATH detection and Windows support ([92ed195](https://github.com/theexperiencecompany/gaia/commit/92ed19543c5ce648820c945274b208525d7ac964))
* resolve 11 bugs across CLI init/start/stop/status lifecycle ([4be0995](https://github.com/theexperiencecompany/gaia/commit/4be09954179bf5c951e8687b54556fbc5264844f))
* update version to 0.1.13 in package.json; enhance step labels and add loading message in init screen ([c378db2](https://github.com/theexperiencecompany/gaia/commit/c378db21a1c5f2fb8e80e2ee4f3366473ec79885))
