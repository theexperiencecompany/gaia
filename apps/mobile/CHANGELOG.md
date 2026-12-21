# Changelog

## [0.10.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.9.0...mobile-v0.10.0) (2026-12-05)


### Features

* **api:** give tracked-todo trigger subscriptions a lifetime: max_fires and expires_at ([#2066](https://github.com/theexperiencecompany/gaia/issues/2066)) ([4511b6c](https://github.com/theexperiencecompany/gaia/commit/4511b6c7052e4e848f31c2f481057a744f62e6e4))
* **api:** standing permissions, task- or app-scoped, and a judge that reads the chat in order ([#2009](https://github.com/theexperiencecompany/gaia/issues/2009)) ([9ee97d4](https://github.com/theexperiencecompany/gaia/commit/9ee97d4d41192eefe0b5905e1d6f1af823d94499))
* **briefing:** daily and weekly briefs, heygaia.link sharing, and OpenUI artifacts ([#1853](https://github.com/theexperiencecompany/gaia/issues/1853)) ([b0c7d7c](https://github.com/theexperiencecompany/gaia/commit/b0c7d7c38edec5d4d4e7a1b497b792efe5b925ec))
* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))
* **delivery:** presence-aware, one-place proactive messaging ([#1523](https://github.com/theexperiencecompany/gaia/issues/1523)) ([39887cf](https://github.com/theexperiencecompany/gaia/commit/39887cfe9e9fe0b6c7a1fe5daa916cf09eac2b2f))
* **settings:** quiet hours are the user's own, set on a noon-to-noon slider ([#1664](https://github.com/theexperiencecompany/gaia/issues/1664)) ([074b108](https://github.com/theexperiencecompany/gaia/commit/074b1089d6e92d0b64988fbcdbf4b53f13db9939))
* **todos:** give every tracked todo its own chat, led by what woke each run ([#1561](https://github.com/theexperiencecompany/gaia/issues/1561)) ([7fa8464](https://github.com/theexperiencecompany/gaia/commit/7fa84648be37066f58b4929dc0f8a0c468d8f1f9))
* **web:** migrate HeroUI v2 → v3 (perf 77→100) ([#1577](https://github.com/theexperiencecompany/gaia/issues/1577)) ([61acd9c](https://github.com/theexperiencecompany/gaia/commit/61acd9c8b6cfacbebb5d161714756addd1dbe991))
* **web:** see, edit and turn off a job's Runs only when rule ([#1661](https://github.com/theexperiencecompany/gaia/issues/1661)) ([e89213c](https://github.com/theexperiencecompany/gaia/commit/e89213c039dfe86ae238d1d0bdf0cbc8b896243a))
* **web:** the visible fixes from the heygaia.io audit ([#1539](https://github.com/theexperiencecompany/gaia/issues/1539)) ([fc67d3d](https://github.com/theexperiencecompany/gaia/commit/fc67d3d8301634b4cd807ab6e3a5ee8c18861bc1))


### Bug Fixes

* **bots:** point every bot link at one set of handles ([#1672](https://github.com/theexperiencecompany/gaia/issues/1672)) ([68858b3](https://github.com/theexperiencecompany/gaia/commit/68858b3cc47eacf4552a860e09050958500231e1))
* **comms:** one GAIA that reacts instead of replying "on it" and never claims unconfirmed work ([#1669](https://github.com/theexperiencecompany/gaia/issues/1669)) ([254537b](https://github.com/theexperiencecompany/gaia/commit/254537b4982dc1d6b2752516a5a3ba8bfd161407))
* **integrations:** connect links show what they connect, Dodo re-registers a forgotten client, and the clients use generated API types ([#1972](https://github.com/theexperiencecompany/gaia/issues/1972)) ([4c4f833](https://github.com/theexperiencecompany/gaia/commit/4c4f8331b6763ffecdb43037115dba0f494ea9bb))
* **onboarding:** one server event per wizard step, retrying answers save, wait for the bot link, log out ([#1591](https://github.com/theexperiencecompany/gaia/issues/1591)) ([735f860](https://github.com/theexperiencecompany/gaia/commit/735f8606c2cdfcabf67d2ee4470bc7f131d6c23a))
* usage stops at 100% of the monthly allowance with a clear reset date; visible attachment limits ([#1582](https://github.com/theexperiencecompany/gaia/issues/1582)) ([fcfa685](https://github.com/theexperiencecompany/gaia/commit/fcfa6850cafff3a21fa27d7148b57bcde0f85618))
* **usage:** budget-wall cards name the wall that bound, and bots relay its message ([#1663](https://github.com/theexperiencecompany/gaia/issues/1663)) ([f97cea1](https://github.com/theexperiencecompany/gaia/commit/f97cea101c56c03adb9ec265dffbc6938f9007f3))

## [0.9.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.8.1...mobile-v0.9.0) (2026-10-26)


### Features

* activation-mode executor, HIL approval ledger, native reactions ([#1252](https://github.com/theexperiencecompany/gaia/issues/1252)) ([e183f36](https://github.com/theexperiencecompany/gaia/commit/e183f365bf341d5b17df06e4d164ef4756da6cba))
* **agent:** per-user standing instructions with approval-gated agent saves, and a skill update path ([#1478](https://github.com/theexperiencecompany/gaia/issues/1478)) ([819d2e0](https://github.com/theexperiencecompany/gaia/commit/819d2e064556d34df4bc751213449ae0559ac006))
* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* **comms:** write the silence and reaction directives as tags ([#1274](https://github.com/theexperiencecompany/gaia/issues/1274)) ([c45349b](https://github.com/theexperiencecompany/gaia/commit/c45349baf5e0b700d9f1bbdc3457349bc5474815))
* **email:** inbox desk, thread todos, standing rules and sub-todos (combined stack) ([#1341](https://github.com/theexperiencecompany/gaia/issues/1341)) ([16c9682](https://github.com/theexperiencecompany/gaia/commit/16c9682af1909f510e2cb36f76e96452b66d5776))
* **integrations:** connect several accounts per Composio integration ([#1315](https://github.com/theexperiencecompany/gaia/issues/1315)) ([3726cec](https://github.com/theexperiencecompany/gaia/commit/3726cec408bd91ae9a523a2b52311fb415b5da8f))
* paid-only GAIA — subscription gate, pay-first onboarding, one-tap bot linking ([#1161](https://github.com/theexperiencecompany/gaia/issues/1161)) ([6f1a7a7](https://github.com/theexperiencecompany/gaia/commit/6f1a7a71429a7287a0422b9dcee2d84ef0456376))
* **todos:** tracked todos always run on the agent; HIL ledger and code mode on by default ([#1269](https://github.com/theexperiencecompany/gaia/issues/1269)) ([08688d9](https://github.com/theexperiencecompany/gaia/commit/08688d9491f44aee0e4ef934955d54dd88cf8359))
* **ts:** make tsrs the repo's TypeScript compiler ([#1454](https://github.com/theexperiencecompany/gaia/issues/1454)) ([649279b](https://github.com/theexperiencecompany/gaia/commit/649279b386762a5c46a0a0e1cac863ee376e07ad))


### Bug Fixes

* **chat:** a single dollar sign is currency, not math ([#1277](https://github.com/theexperiencecompany/gaia/issues/1277)) ([6d8270d](https://github.com/theexperiencecompany/gaia/commit/6d8270d46b5ef4272851d69649cae870b7e08375))
* **chat:** keep a reaction turn's tool cards on screen ([#1397](https://github.com/theexperiencecompany/gaia/issues/1397)) ([720d108](https://github.com/theexperiencecompany/gaia/commit/720d108662a96663ec6617d38400dc2d26b8c040))
* clear SonarCloud quality-gate bugs, vulnerabilities and hotspots ([#1266](https://github.com/theexperiencecompany/gaia/issues/1266)) ([318ec5e](https://github.com/theexperiencecompany/gaia/commit/318ec5ea6c1334a2bb333a459707be4a8080136e))
* **integrations:** batch MCP credential checks, read-only status overlay ([#1306](https://github.com/theexperiencecompany/gaia/issues/1306)) ([4e254e4](https://github.com/theexperiencecompany/gaia/commit/4e254e423924a1088b34f6c2c731118818601d7c))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))

## [0.8.1](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.8.0...mobile-v0.8.1) (2026-09-13)


### Bug Fixes

* **web:** point Tailwind [@source](https://github.com/source) globs at the app's node_modules, not the root ([#1162](https://github.com/theexperiencecompany/gaia/issues/1162)) ([f1e7282](https://github.com/theexperiencecompany/gaia/commit/f1e72823b1139189c20278c902affee31f278b4f))

## [0.8.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.7.0...mobile-v0.8.0) (2026-08-25)


### Features

* Extract PDF/DOCX/XLSX/PPTX/CSV locally via anydoc + pdf-inspector ([#890](https://github.com/theexperiencecompany/gaia/issues/890)) ([e6c71c4](https://github.com/theexperiencecompany/gaia/commit/e6c71c4285347c134a5db6857cb46926033e97c6))
* free-tier usage caps + pro cost-based limits ([#855](https://github.com/theexperiencecompany/gaia/issues/855)) ([606b495](https://github.com/theexperiencecompany/gaia/commit/606b49520b735f00d6199673728a263f3ac48839))
* **gmail:** inbox summary tool, body normalization, and agent docs ([#783](https://github.com/theexperiencecompany/gaia/issues/783)) ([0edf4a4](https://github.com/theexperiencecompany/gaia/commit/0edf4a4e9e705e337d52cb6502c184da4d3d1144))
* **hil:** dynamic human-in-the-loop approvals for destructive tools ([#856](https://github.com/theexperiencecompany/gaia/issues/856)) ([f63540f](https://github.com/theexperiencecompany/gaia/commit/f63540fce41aae798e3ce681e6de3f26e5ece70e))
* **mobile:** unified streaming tool chain with subagent + HIL visibility, card contract sweep ([#1098](https://github.com/theexperiencecompany/gaia/issues/1098)) ([0924ce2](https://github.com/theexperiencecompany/gaia/commit/0924ce2e77dfab5643e719e379cf7892de33240e))
* **observability:** wide-event enforcement across all surfaces — evlog gates, Babel bots scanner, min-score rework, gate simplification ([#884](https://github.com/theexperiencecompany/gaia/issues/884)) ([5040dca](https://github.com/theexperiencecompany/gaia/commit/5040dca5373f11f28394d234469e4d1c3cd6fb45))


### Bug Fixes

* **api:** drop removed ast aliases so config schema dump works on Python 3.12+ ([#878](https://github.com/theexperiencecompany/gaia/issues/878)) ([beebc92](https://github.com/theexperiencecompany/gaia/commit/beebc92c7b97487dcbc8ff5004932c43b3e45281))
* **api:** gracefully handle Composio NotFoundError for unconnected accounts ([#932](https://github.com/theexperiencecompany/gaia/issues/932)) ([4fa33a4](https://github.com/theexperiencecompany/gaia/commit/4fa33a4b425e91291509ea1fc09a8ca4cfbf8493))
* **bots:** stop truncating replies and losing bubbles; one splitter for message breaks ([#1051](https://github.com/theexperiencecompany/gaia/issues/1051)) ([c542095](https://github.com/theexperiencecompany/gaia/commit/c5420959cecab7a55fdf7f7879aa0fd827189461))
* **mobile:** chat streaming correctness, markdown parity, and conversation sync ([#1077](https://github.com/theexperiencecompany/gaia/issues/1077)) ([a4d1381](https://github.com/theexperiencecompany/gaia/commit/a4d13810025b7971b848cd4d4d8b4a050822cd1c))
* **quality:** repair lint errors blocking the PR quality gate ([#870](https://github.com/theexperiencecompany/gaia/issues/870)) ([d4b5605](https://github.com/theexperiencecompany/gaia/commit/d4b56055eb6e3e938f2dd2e85ba36c28f7d2bdce))
* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))

## [0.7.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.6.1...mobile-v0.7.0) (2026-07-03)


### Features

* **openui:** adopt @openuidev/react-ui, themed to GAIA ([#830](https://github.com/theexperiencecompany/gaia/issues/830)) ([83f392b](https://github.com/theexperiencecompany/gaia/commit/83f392ba569d3ca85d53a99a07b925d0f4810c3b))

## [0.6.1](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.6.0...mobile-v0.6.1) (2026-06-21)


### Bug Fixes

* **agents:** agent prompt clarity — OpenUI reliability, result surfacing, orchestration discipline ([#776](https://github.com/theexperiencecompany/gaia/issues/776)) ([1846fd7](https://github.com/theexperiencecompany/gaia/commit/1846fd75cc62f1db92d3a399dd826b3e4eb3ac8c))

## [0.6.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.5.0...mobile-v0.6.0) (2026-06-12)


### Features

* **api:** add notification agent tools ([#662](https://github.com/theexperiencecompany/gaia/issues/662)) ([82ca761](https://github.com/theexperiencecompany/gaia/commit/82ca761b59df444dcfc5dca5c250e945621f2420))
* deliver agent-generated files to bot users + docgen skill migration ([#734](https://github.com/theexperiencecompany/gaia/issues/734)) ([b71c062](https://github.com/theexperiencecompany/gaia/commit/b71c062054c62e6809651081c858d9bb9b484928))
* **mobile:** expo-av migration, perf, sidebar refactor, auth + UX fixes ([#679](https://github.com/theexperiencecompany/gaia/issues/679)) ([3950431](https://github.com/theexperiencecompany/gaia/commit/3950431f061d1cd9891b922f724960dc1acea247))
* **mobile:** upgrade heroui-native to 1.0.1 and lift shared chat types ([9790182](https://github.com/theexperiencecompany/gaia/commit/9790182ff6944a1921a47111272b26c0e5b76b4f))
* Redesign chat UI, remove clutter, and enhance performance ([#678](https://github.com/theexperiencecompany/gaia/issues/678)) ([af70ebf](https://github.com/theexperiencecompany/gaia/commit/af70ebfdccc2e85230e6cb84c4ca3270b048d381))
* **wake-word:** cross-platform 'Hey GAIA' on-device detection ([#689](https://github.com/theexperiencecompany/gaia/issues/689)) ([413a39b](https://github.com/theexperiencecompany/gaia/commit/413a39b03db2fd63c6d296a3e9ecbe23f7dd9d32))


### Bug Fixes

* **api,mobile:** migrate ValueError to AppError, improve Reddit logging, fix contact dedup, update EAS project ([eafd0a8](https://github.com/theexperiencecompany/gaia/commit/eafd0a8ef0b97ef90a479790c9ce7def393429f9))
* **mobile:** disable New Architecture on Android to fix expo-av crash ([b7f788d](https://github.com/theexperiencecompany/gaia/commit/b7f788df2245abbd4627e9c75f15571d10bb5659))

## [0.5.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.4.0...mobile-v0.5.0) (2026-04-05)


### Features

* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))
* **whatsapp:** integrate WhatsApp via Kapso ([#581](https://github.com/theexperiencecompany/gaia/issues/581)) ([c870d16](https://github.com/theexperiencecompany/gaia/commit/c870d16ef63cc103c6ce465cf029f17b449c91a3))


### Performance Improvements

* remove barrel exports for faster HMR and build times ([#569](https://github.com/theexperiencecompany/gaia/issues/569)) ([70388ff](https://github.com/theexperiencecompany/gaia/commit/70388ffb681f6910e11dfae8d005825ceee4285e))
* **todos:** Comprehensive performance and UX improvements ([#566](https://github.com/theexperiencecompany/gaia/issues/566)) ([cf5f7d4](https://github.com/theexperiencecompany/gaia/commit/cf5f7d49665da38ebf014efae6c24237df8e3121))

## [0.4.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.3.0...mobile-v0.4.0) (2026-02-27)


### Features

* langchain middleware implementation, VFS and skills support ([#515](https://github.com/theexperiencecompany/gaia/issues/515)) ([65d1fde](https://github.com/theexperiencecompany/gaia/commit/65d1fde5bdc988bea0ce617a5994483b076262b6))


### Bug Fixes

* update package dependencies and add new cloudflare config files ([#507](https://github.com/theexperiencecompany/gaia/issues/507)) ([ae0fccd](https://github.com/theexperiencecompany/gaia/commit/ae0fccd9853ad0582b491e9a2f5d5f6e06faa136))
* update package dependencies and add new cloudflare configuration files ([7ff4a3c](https://github.com/theexperiencecompany/gaia/commit/7ff4a3c1b189ff59573928d94925afeb1a761214))

## [0.3.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.2.0...mobile-v0.3.0) (2026-02-16)


### Features

* automatic creation of workflows ([#459](https://github.com/theexperiencecompany/gaia/issues/459)) ([f8391a2](https://github.com/theexperiencecompany/gaia/commit/f8391a2f983063b7059b79bcb169b2717b1e8e19))
* **workflows:** improve MCP orchestration and improve tooling, indexing, execution history ([#462](https://github.com/theexperiencecompany/gaia/issues/462)) ([7f79f14](https://github.com/theexperiencecompany/gaia/commit/7f79f14304cf1530a761bfcd375a75d121eddd65))

## [0.2.0](https://github.com/theexperiencecompany/gaia/compare/mobile-v0.1.1...mobile-v0.2.0) (2026-01-28)


### Features

* Add a new connect drawer component, integrate it into the chat input ([4f96e06](https://github.com/theexperiencecompany/gaia/commit/4f96e06e082758210b8c553e3fa1fc0f328dbcc6))
* add email compose and accordion components, and update mobile auth callback URI. ([cbbd7ee](https://github.com/theexperiencecompany/gaia/commit/cbbd7ee79792df7d8a3239041abc91dccca1bf8f))
* add NotificationProvider and responsive utilities ([4d621ec](https://github.com/theexperiencecompany/gaia/commit/4d621ec778e57de8164422176d6515b6a811dbfc))
* add NotificationProvider and UI updates ([#422](https://github.com/theexperiencecompany/gaia/issues/422)) ([8608485](https://github.com/theexperiencecompany/gaia/commit/8608485f6e4e3372af6919b1c22cd5cb38804642))
* Centralize authentication logic and types into dedicated API and types files. ([577414a](https://github.com/theexperiencecompany/gaia/commit/577414a986ea9c2c51259d35fddc9a6c26dfe54c))
* Centralize chat API calls and types into a new module and add loading states to the chat UI. ([907b7a3](https://github.com/theexperiencecompany/gaia/commit/907b7a3ba0323d17856d3a2181d53bc00b683dfa))
* Display tool data cards and interactive follow-up actions within chat messages, and update chat stream to support them. ([c9a6de1](https://github.com/theexperiencecompany/gaia/commit/c9a6de1795acb29fda92e02eb952f13a4dc7d3f9))
* Enhance chat functionality with progress indicators, follow-up actions, and improved message handling ([f4c1a4b](https://github.com/theexperiencecompany/gaia/commit/f4c1a4bd736003fc0b4777118bf8e36036004074))
* Implement bearer token authentication for mobile clients, update app configuration ([26d3012](https://github.com/theexperiencecompany/gaia/commit/26d3012473c066b49e21e252c5e322435d1df7d3))
* Implement mobile API client and dynamic chat history ([b6bd5c8](https://github.com/theexperiencecompany/gaia/commit/b6bd5c829d8fc61d092aabb202a5a4cedaa41614))
* Implement playful AI thinking messages and integrate a new loading state into chat bubbles, replacing the standalone progress indicator. ([16fd5b7](https://github.com/theexperiencecompany/gaia/commit/16fd5b7ff057da86d3b83e6d97f14df3a497e1c9))
* Implement secure WebSocket authentication via subprotocols and enhance notification error handling for mobile. ([ac16851](https://github.com/theexperiencecompany/gaia/commit/ac168518566a45b1b1db874a8e03a52c1c49ab15))
* init push noti det up ([1d1e0cd](https://github.com/theexperiencecompany/gaia/commit/1d1e0cd66e09a8ee79c4c186ac00e435af67ca3c))
* Integrate Zustand for state management, enhance chat functionality, and support multi-part messages in chat UI ([386a040](https://github.com/theexperiencecompany/gaia/commit/386a0406589acc072acb03dcef36151f91da6acb))
* Introduce a settings sheet, refactor chat UI components to use styling utilities, and remove the model selector. ([bd1fbdb](https://github.com/theexperiencecompany/gaia/commit/bd1fbdbdc2e186c3b50c43854f0aeb2952b4c355))
* Introduce chat streaming functionality and integreate Hero UI native ([#410](https://github.com/theexperiencecompany/gaia/issues/410)) ([186e0cb](https://github.com/theexperiencecompany/gaia/commit/186e0cbec1344bb218d783da50cb2a1931f7a305))
* Introduce chat streaming functionality with a new SSE client and integrate into chat components. ([19f1078](https://github.com/theexperiencecompany/gaia/commit/19f10787ebe2ff46ac68edbc4854159d624605fb))
* migrate ConnectDrawer from BottomSheet to Popover and simplify root layout views` ([fcbab55](https://github.com/theexperiencecompany/gaia/commit/fcbab5535998007f89dd01b39ab68d20f3ea303c))
* **mobile:** configure custom notification sound (uwu.mp3) ([d7c1276](https://github.com/theexperiencecompany/gaia/commit/d7c12769a47bfb41677793f2ce1b4997f10ab933))
* **notifications:** enhance push notification handling and add Firebase setup instructions ([0c5c299](https://github.com/theexperiencecompany/gaia/commit/0c5c299572d47cbdecfb38fd370976203985d8ea))
* **notifications:** implement real-time notifications via WebSocket and add related hooks ([2756256](https://github.com/theexperiencecompany/gaia/commit/27562566d6ed826161decaadd5d146968106f76c))
* push notification for mobile app ([#421](https://github.com/theexperiencecompany/gaia/issues/421)) ([a00820f](https://github.com/theexperiencecompany/gaia/commit/a00820feafa8288488384d1f9ffdcfcaf4431cb7))
* Refactor chat components for improved functionality and UI consistency, including loading states, message handling, and sidebar interactions. ([8187cda](https://github.com/theexperiencecompany/gaia/commit/8187cdaf7d31d86b75f0a61558b706903e1395ee))
* refactor chat UI by extracting message bubble and input components, and simplifying global CSS colors ([1176d45](https://github.com/theexperiencecompany/gaia/commit/1176d4576e009a8545ab555a5bc2e4c850329829))
* update app configuration and enhance chat functionality with new features ([09933fa](https://github.com/theexperiencecompany/gaia/commit/09933fa7046832cdd53b1a0953c437571640ae29))


### Bug Fixes

* **notifications:** refactor push notification setup and improve token management ([5f465a3](https://github.com/theexperiencecompany/gaia/commit/5f465a3e251be3db89f2cfd6752153c5413bfb4e))
* sensitive bar visualizer bug fixed ([9af70b2](https://github.com/theexperiencecompany/gaia/commit/9af70b2333f53be1b767360b34a6461bc4a1eccb))
* Use router.replace instead of router.push in handleSelectChat to prevent page stacking ([300e2d1](https://github.com/theexperiencecompany/gaia/commit/300e2d15cf76011f3ca99d8a4e676faa85fdf076))
