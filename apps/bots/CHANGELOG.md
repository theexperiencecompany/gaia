# Changelog

## [2.2.0](https://github.com/theexperiencecompany/gaia/compare/bots-v2.1.0...bots-v2.2.0) (2027-01-02)


### Features

* **bots:** bots read what they owe from Postgres, not RabbitMQ ([#3060](https://github.com/theexperiencecompany/gaia/issues/3060)) ([f5d2fd3](https://github.com/theexperiencecompany/gaia/commit/f5d2fd38ff0469378d2c06d5b482ce4518314863))
* **bots:** iMessage shows a browser task as one card that updates ([#2897](https://github.com/theexperiencecompany/gaia/issues/2897)) ([29892fd](https://github.com/theexperiencecompany/gaia/commit/29892fdffca3e5e81651cb8f76fe699bfab2b3d5))
* **browser:** GAIA fills several forms at once, each in its own browser, with one review ([#3153](https://github.com/theexperiencecompany/gaia/issues/3153)) ([dbe642b](https://github.com/theexperiencecompany/gaia/commit/dbe642b2c957ae393f26fd03fb10c76bb3d51e18))
* **chat:** temporary chats GAIA never learns from and deletes when they end ([#2946](https://github.com/theexperiencecompany/gaia/issues/2946)) ([eb392fe](https://github.com/theexperiencecompany/gaia/commit/eb392fe51113120eb6791a2c2fb94bafbf3026a5))
* **connectors:** connect any CLI, REST API or SDK as an integration, on Cloud and self-host ([#2036](https://github.com/theexperiencecompany/gaia/issues/2036)) ([d297804](https://github.com/theexperiencecompany/gaia/commit/d29780420b17fa3169cb9e21fa4a3423097013cd))
* **hil:** asks are written from facts and sent right away; a reply answers what it was asked ([#2330](https://github.com/theexperiencecompany/gaia/issues/2330)) ([0376d4f](https://github.com/theexperiencecompany/gaia/commit/0376d4f7785a33b60898b30e69f77f07e64904e3))
* **settings:** scan a QR code to connect Telegram, WhatsApp and iMessage ([#2924](https://github.com/theexperiencecompany/gaia/issues/2924)) ([ba3815c](https://github.com/theexperiencecompany/gaia/commit/ba3815c1e9568c98b1a019ac1c2062777aad403b))
* **tell:** one path for GAIA to tell the user from facts; links ride as buttons ([#2328](https://github.com/theexperiencecompany/gaia/issues/2328)) ([ca1da32](https://github.com/theexperiencecompany/gaia/commit/ca1da328581eea58f236bf13792ac5caae68fdf4))
* **tell:** one path for GAIA to tell the user from facts; links ride as buttons ([#2328](https://github.com/theexperiencecompany/gaia/issues/2328)) ([ca1da32](https://github.com/theexperiencecompany/gaia/commit/ca1da328581eea58f236bf13792ac5caae68fdf4))


### Bug Fixes

* **api:** public pages, logs and Discord cards show only what they need to ([#3027](https://github.com/theexperiencecompany/gaia/issues/3027)) ([c44c409](https://github.com/theexperiencecompany/gaia/commit/c44c409b51e4ada79562b65833b1029bdf795f26))
* **approvals:** send means send, GAIA takes your word, and an email shows once ([#3050](https://github.com/theexperiencecompany/gaia/issues/3050)) ([e53290c](https://github.com/theexperiencecompany/gaia/commit/e53290c96b14468ddd314146ae0e21e4fdbb1d8c))
* apps get a tool's data instead of [object Object], and a long unclosed code block no longer slows a bot ([795b651](https://github.com/theexperiencecompany/gaia/commit/795b65122823b288205a74c636b43e36fe458301))
* apps in chat get their tool's data, and an unclosed code block no longer stalls a bot ([#2736](https://github.com/theexperiencecompany/gaia/issues/2736)) ([795b651](https://github.com/theexperiencecompany/gaia/commit/795b65122823b288205a74c636b43e36fe458301))
* **auth:** check who finishes a connection, link or first signup ([#3030](https://github.com/theexperiencecompany/gaia/issues/3030)) ([26b54f1](https://github.com/theexperiencecompany/gaia/commit/26b54f1d970119de4ad1f3c9648a6eec31b27e7f))
* **auth:** sign-ins, pairing links and shared keys act only for their owner ([#2956](https://github.com/theexperiencecompany/gaia/issues/2956)) ([799aa28](https://github.com/theexperiencecompany/gaia/commit/799aa2803591b35cbb0c0c2f206cb1feb48cf8e9))
* **bots:** a browser run shows one photo that updates, not one per page ([#2744](https://github.com/theexperiencecompany/gaia/issues/2744)) ([5d64177](https://github.com/theexperiencecompany/gaia/commit/5d64177d5e0ff2ffffcb4fe37f15d26de61aba85))
* **bots:** a Slack channel reply mentions the person who asked ([#2774](https://github.com/theexperiencecompany/gaia/issues/2774)) ([502a64a](https://github.com/theexperiencecompany/gaia/commit/502a64af6e1e0e0011259ee0bebfcc29574da7d6))
* **bots:** a Telegram call that hits a network blip is tried again ([#2559](https://github.com/theexperiencecompany/gaia/issues/2559)) ([34a99d5](https://github.com/theexperiencecompany/gaia/commit/34a99d52519e5e701e8fdf1ba12006f4619a404a))
* **bots:** a very long blank run no longer freezes the bot ([#2681](https://github.com/theexperiencecompany/gaia/issues/2681)) ([fe930c3](https://github.com/theexperiencecompany/gaia/commit/fe930c3a758959b45d68ccef733abe0c8f8fa6b2))
* **bots:** bot messages keep their links, code and account ([#2537](https://github.com/theexperiencecompany/gaia/issues/2537)) ([fecde4a](https://github.com/theexperiencecompany/gaia/commit/fecde4a970bf141c241a96ac3a93e34858215ed9))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **hil:** approvals name everyone an action reaches, and unlisted tools ask first ([#3034](https://github.com/theexperiencecompany/gaia/issues/3034)) ([02f6589](https://github.com/theexperiencecompany/gaia/commit/02f65893776ebb1d561301851d587fa7e3769fcc))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **security:** close an internal-network hole, and clear what fails the SonarCloud gate ([#2628](https://github.com/theexperiencecompany/gaia/issues/2628)) ([5048dbe](https://github.com/theexperiencecompany/gaia/commit/5048dbe50f0d43ed4d99796a8920a39e5a472f26))


### Performance Improvements

* **ci:** a merge reaches production sooner ([#2553](https://github.com/theexperiencecompany/gaia/issues/2553)) ([698af3e](https://github.com/theexperiencecompany/gaia/commit/698af3ee9223fa83fffa1df178c405cc032ed60b))
* **ci:** cut PR, merge-queue and deploy wall time and ratchet speed budgets ([#2917](https://github.com/theexperiencecompany/gaia/issues/2917)) ([b9bd86d](https://github.com/theexperiencecompany/gaia/commit/b9bd86df15662ae37b1fdf283487b210b1038fe1))
* **ci:** parallelize E2E, Postgres contract, bot, mutation, and pipeline verification lanes ([#2969](https://github.com/theexperiencecompany/gaia/issues/2969)) ([0ebee5e](https://github.com/theexperiencecompany/gaia/commit/0ebee5ec253b29021879396c4caeeb3edd86eb09))
* **ci:** prebuilt postgres:ci, omit reused jobs, shard web-screens, balance web-e2e-screen, and fix CI flakes ([#2921](https://github.com/theexperiencecompany/gaia/issues/2921)) ([279fb11](https://github.com/theexperiencecompany/gaia/commit/279fb117e0ef365e9c96146227f314009e00a2a2))
* **ci:** the slowest queue tests are split and stop waiting on the clock ([#2554](https://github.com/theexperiencecompany/gaia/issues/2554)) ([72fc7cf](https://github.com/theexperiencecompany/gaia/commit/72fc7cfad9309e006554c8e1a9a518c17114bc50))
* **web:** client-only chat switches, Radix/cronstrue/fuse diet, and sub-200 MB dev idle RAM ([#3107](https://github.com/theexperiencecompany/gaia/issues/3107)) ([0357f94](https://github.com/theexperiencecompany/gaia/commit/0357f94a3b9b9b53b94dec596ecfa7dec6c1308d))
* **web:** optimize navigation, interactions, bundles, and local dev RAM/CPU ([#3105](https://github.com/theexperiencecompany/gaia/issues/3105)) ([29d7a68](https://github.com/theexperiencecompany/gaia/commit/29d7a68e08a1f94ee8e57c24464331c6dfa6a384))

## [2.1.0](https://github.com/theexperiencecompany/gaia/compare/bots-v2.0.0...bots-v2.1.0) (2026-12-06)


### Features

* **browser:** the executor drives the browser itself; delete the Browser-Use job path ([#2088](https://github.com/theexperiencecompany/gaia/issues/2088)) ([08d7297](https://github.com/theexperiencecompany/gaia/commit/08d72977cf639a2f8678340bbd45de6ed2bf0a96))

## [2.0.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.8.0...bots-v2.0.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119))

### Features

* **api:** a restarted bot resumes the events stream after what it delivered, and voice reads wire 2 ([#1958](https://github.com/theexperiencecompany/gaia/issues/1958)) ([b83dd4b](https://github.com/theexperiencecompany/gaia/commit/b83dd4bb7659762766ab433af0f6eb5db6883947))
* **api:** a stream's request event carries its real bytes, and the bots log their git commit ([#1946](https://github.com/theexperiencecompany/gaia/issues/1946)) ([2bc8074](https://github.com/theexperiencecompany/gaia/commit/2bc807406db36877aaaff59d65cc69d6b13caab6))
* **bots:** render interactive tool cards on the conversation runtime ([#2085](https://github.com/theexperiencecompany/gaia/issues/2085)) ([743a0f0](https://github.com/theexperiencecompany/gaia/commit/743a0f05868cf71a7f7d5fba5c6b61b52cb91e63))
* **briefing:** daily and weekly briefs, heygaia.link sharing, and OpenUI artifacts ([#1853](https://github.com/theexperiencecompany/gaia/issues/1853)) ([b0c7d7c](https://github.com/theexperiencecompany/gaia/commit/b0c7d7c38edec5d4d4e7a1b497b792efe5b925ec))
* **ci:** nx decides what CI runs; stop the self-made flakes and silent passes ([#1569](https://github.com/theexperiencecompany/gaia/issues/1569)) ([c722c9c](https://github.com/theexperiencecompany/gaia/commit/c722c9c021df2a050773dfe34cb2d9040bed2aeb))
* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))
* **observability:** every alert rule reaches prod, every user-facing failure has a signal, and alerts name what broke ([#1911](https://github.com/theexperiencecompany/gaia/issues/1911)) ([e8ea875](https://github.com/theexperiencecompany/gaia/commit/e8ea8752ea7eda08d6a0d36681ebf7fb41553e32))
* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119)) ([ab81e02](https://github.com/theexperiencecompany/gaia/commit/ab81e0251c4d6b95b10d2d19a60f612f4c2c8ed6))


### Bug Fixes

* **api:** an approved browser task runs instead of failing at the redeem ([#2045](https://github.com/theexperiencecompany/gaia/issues/2045)) ([571ec3e](https://github.com/theexperiencecompany/gaia/commit/571ec3e76d1142382b4865e3566d5c0272937750))
* **bots:** a brief's image reaches Telegram as image.jpg, not a download named after its signed URL ([#1966](https://github.com/theexperiencecompany/gaia/issues/1966)) ([e44718d](https://github.com/theexperiencecompany/gaia/commit/e44718dbd363a1a96e1d195ac796f2579bb7c439))
* **bots:** a brief's image reaches Telegram as image.jpg, not as a download named after its signed URL ([e44718d](https://github.com/theexperiencecompany/gaia/commit/e44718dbd363a1a96e1d195ac796f2579bb7c439))
* **bots:** a live preview of a long one-line code block no longer re-splits the same text forever ([#1904](https://github.com/theexperiencecompany/gaia/issues/1904)) ([0343bae](https://github.com/theexperiencecompany/gaia/commit/0343bae3619781761bb21e214a5d30e2fd845e21))
* **bots:** a reaction the bot had not placed is placed once after a restart ([#1962](https://github.com/theexperiencecompany/gaia/issues/1962)) ([cec9faa](https://github.com/theexperiencecompany/gaia/commit/cec9faaeb8dc603df4a0a3725fd07e40c43c9a25))
* **bots:** images reach Telegram and WhatsApp as photos, the way a person sends them ([#1981](https://github.com/theexperiencecompany/gaia/issues/1981)) ([6f17e14](https://github.com/theexperiencecompany/gaia/commit/6f17e140fb91e644d25cffa3710690ae73612c5d))
* **bots:** reading one large conversation event no longer rescans it on every network chunk ([#1913](https://github.com/theexperiencecompany/gaia/issues/1913)) ([335aff2](https://github.com/theexperiencecompany/gaia/commit/335aff29d70abcf8eaf458fe89a2b3d313342862))
* **bots:** ship the identity file in the bot images ([#1677](https://github.com/theexperiencecompany/gaia/issues/1677)) ([c8fbbc9](https://github.com/theexperiencecompany/gaia/commit/c8fbbc91f6629f621f8f4316bdde7f896882dd55))
* **browser:** serve the live view under /api/v1 so its socket upgrades behind every proxy ([#1578](https://github.com/theexperiencecompany/gaia/issues/1578)) ([35625ca](https://github.com/theexperiencecompany/gaia/commit/35625ca019f70c057165ac0a95d2c26780bacba8))
* **comms:** one GAIA that reacts instead of replying "on it" and never claims unconfirmed work ([#1669](https://github.com/theexperiencecompany/gaia/issues/1669)) ([254537b](https://github.com/theexperiencecompany/gaia/commit/254537b4982dc1d6b2752516a5a3ba8bfd161407))
* **conversation:** finished work always reaches the reply, and approval acks read naturally ([#2012](https://github.com/theexperiencecompany/gaia/issues/2012)) ([e7b827d](https://github.com/theexperiencecompany/gaia/commit/e7b827da669bd17290eed1917663c6a5d8eacf5d))
* **deps:** close the open npm Dependabot alerts ([#1630](https://github.com/theexperiencecompany/gaia/issues/1630)) ([7b2c8cd](https://github.com/theexperiencecompany/gaia/commit/7b2c8cdfb6e9b7553ea0d025a139368a46a30b53))
* inbox desk drafts first, background handoffs reach the user, "stop asking" grants permission, WorkOS impersonation ([#2092](https://github.com/theexperiencecompany/gaia/issues/2092)) ([ad3cb79](https://github.com/theexperiencecompany/gaia/commit/ad3cb799cde749e4cc8d18578c626bba97698219))
* **integrations:** connect links show what they connect, Dodo re-registers a forgotten client, and the clients use generated API types ([#1972](https://github.com/theexperiencecompany/gaia/issues/1972)) ([4c4f833](https://github.com/theexperiencecompany/gaia/commit/4c4f8331b6763ffecdb43037115dba0f494ea9bb))


### Performance Improvements

* **ci:** web e2e and bot scenarios run in two shards each instead of one 33-minute job ([#1877](https://github.com/theexperiencecompany/gaia/issues/1877)) ([6c5ef98](https://github.com/theexperiencecompany/gaia/commit/6c5ef988fbf187ab671c53f16d1eac1bb248dcc6))
* **conversation:** the events stream sends each card once, changes as patches, and resumes after a head ([#1945](https://github.com/theexperiencecompany/gaia/issues/1945)) ([d85016a](https://github.com/theexperiencecompany/gaia/commit/d85016a7deaa23ad70eaca7276a02398d03d0dff))
* cut our latency around the comms model call on web and bots ([#1831](https://github.com/theexperiencecompany/gaia/issues/1831)) ([837d31b](https://github.com/theexperiencecompany/gaia/commit/837d31b994c23dc5c3566ac906f88aa3b35e3e67))

## [1.8.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.7.0...bots-v1.8.0) (2026-10-26)


### Features

* activation-mode executor, HIL approval ledger, native reactions ([#1252](https://github.com/theexperiencecompany/gaia/issues/1252)) ([e183f36](https://github.com/theexperiencecompany/gaia/commit/e183f365bf341d5b17df06e4d164ef4756da6cba))
* **alerts:** post every undelivered bot message to Slack; send a template outside WhatsApp's 24h window ([#1466](https://github.com/theexperiencecompany/gaia/issues/1466)) ([3d79a26](https://github.com/theexperiencecompany/gaia/commit/3d79a2689929a8ecb9e7f55e51c3abd58f3d5a35))
* **analytics:** one typed event catalog behind every PostHog capture ([#1334](https://github.com/theexperiencecompany/gaia/issues/1334)) ([22015dc](https://github.com/theexperiencecompany/gaia/commit/22015dc67ad68ed43fc6be5803a46d9e9888e002))
* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* **api:** paid-only entitlement gate, server side ([#1241](https://github.com/theexperiencecompany/gaia/issues/1241)) ([dea3d78](https://github.com/theexperiencecompany/gaia/commit/dea3d788ef3332c39841a29e4dc7f59eb7f3e67b))
* **bots:** GAIA reacts natively on iMessage ([#1354](https://github.com/theexperiencecompany/gaia/issues/1354)) ([36e2369](https://github.com/theexperiencecompany/gaia/commit/36e236940c7df2656881a024541e6352d2f251e6))
* bring back the non-browser work cut from [#876](https://github.com/theexperiencecompany/gaia/issues/876) ([#1296](https://github.com/theexperiencecompany/gaia/issues/1296)) ([3c63e24](https://github.com/theexperiencecompany/gaia/commit/3c63e24e33fa93d102a3fc24b3f3c9d01a5dba71))
* **browser:** agentic web browsing with Jev and Browser-Use, Chrome by default and Obscura opt-in ([#876](https://github.com/theexperiencecompany/gaia/issues/876)) ([97d85d3](https://github.com/theexperiencecompany/gaia/commit/97d85d326c2732a629a65852781512d9baa0c106))
* **comms:** a texting voice with reactions, silence and working OpenUI, on gpt-5.6-luna ([#1279](https://github.com/theexperiencecompany/gaia/issues/1279)) ([8fcba16](https://github.com/theexperiencecompany/gaia/commit/8fcba1684b31dc696d42432e63bdb68cb9122e0d))
* **comms:** write the silence and reaction directives as tags ([#1274](https://github.com/theexperiencecompany/gaia/issues/1274)) ([c45349b](https://github.com/theexperiencecompany/gaia/commit/c45349baf5e0b700d9f1bbdc3457349bc5474815))
* **deploy:** /health serves the commit, the deploy proves prod runs it, and alerts reach Slack too ([#1374](https://github.com/theexperiencecompany/gaia/issues/1374)) ([017c857](https://github.com/theexperiencecompany/gaia/commit/017c857820e8e59567653def12265508708a9a7a))
* **selfhost:** one-command self-hosting with a single AI key ([#1361](https://github.com/theexperiencecompany/gaia/issues/1361)) ([ef01b95](https://github.com/theexperiencecompany/gaia/commit/ef01b95063edeb9f4534557cfe8d893e704c7a79))
* **ts:** make tsrs the repo's TypeScript compiler ([#1454](https://github.com/theexperiencecompany/gaia/issues/1454)) ([649279b](https://github.com/theexperiencecompany/gaia/commit/649279b386762a5c46a0a0e1cac863ee376e07ad))


### Bug Fixes

* **analytics:** one PostHog identity per person and no silent analytics outages ([#1319](https://github.com/theexperiencecompany/gaia/issues/1319)) ([152f790](https://github.com/theexperiencecompany/gaia/commit/152f7902a0f0d54ed457497ca3a00661589e146e))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))

## [1.7.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.6.0...bots-v1.7.0) (2026-09-13)


### Features

* **api:** expose reminder tools directly, deliver reminders/todos back into their chat ([#1177](https://github.com/theexperiencecompany/gaia/issues/1177)) ([168d3e5](https://github.com/theexperiencecompany/gaia/commit/168d3e572e4619d6abad886d46d1b96fddbb972f))
* **ci:** run CI on the home server with GitHub fallback; move sensitive infra to a private repo ([#1131](https://github.com/theexperiencecompany/gaia/issues/1131)) ([f38a9e6](https://github.com/theexperiencecompany/gaia/commit/f38a9e6c06b3f5e1cd6555c4bea82531f5d2ddca))
* **triggers:** tracked todos that watch external events and wake themselves ([#1176](https://github.com/theexperiencecompany/gaia/issues/1176)) ([28ca57b](https://github.com/theexperiencecompany/gaia/commit/28ca57bbf416ec05be6ad857b8ea9142f59b6950))


### Bug Fixes

* **bots:** one DM, one session, on every platform ([#1128](https://github.com/theexperiencecompany/gaia/issues/1128)) ([9ff3b3d](https://github.com/theexperiencecompany/gaia/commit/9ff3b3dc80b20676c184b68cb63ffbf4167a7541))

## [1.6.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.5.0...bots-v1.6.0) (2026-08-25)


### Features

* agent-first harness — deterministic e2e testing, direct agent invocation, and a leaner CI ([#877](https://github.com/theexperiencecompany/gaia/issues/877)) ([16d7e7e](https://github.com/theexperiencecompany/gaia/commit/16d7e7e494b54c1188d66024cae3df1b786e4423))
* **analytics:** unify PostHog identity on stable user IDs and add core event capture ([#1007](https://github.com/theexperiencecompany/gaia/issues/1007)) ([45e843d](https://github.com/theexperiencecompany/gaia/commit/45e843d4bb7519a3849a7b1491395b1ba9cc4665))
* **bots:** iMessage platform via Photon/Spectrum with Pro gating ([#1016](https://github.com/theexperiencecompany/gaia/issues/1016)) ([8b054d9](https://github.com/theexperiencecompany/gaia/commit/8b054d999ca3791fc9bf141a581a0cbac1a1a4fd))
* **dev:** flag-based dev auth bypass, real login by default ([#883](https://github.com/theexperiencecompany/gaia/issues/883)) ([2c70109](https://github.com/theexperiencecompany/gaia/commit/2c70109bdf5ea087c91a5cf57df2a15e34501170))
* **devx:** ci:local, ci:remote, pr:comments — agent-legible shipping gates ([#1093](https://github.com/theexperiencecompany/gaia/issues/1093)) ([efd45e0](https://github.com/theexperiencecompany/gaia/commit/efd45e0960831e5e729703f6d891ddddda9679c4))
* Extract PDF/DOCX/XLSX/PPTX/CSV locally via anydoc + pdf-inspector ([#890](https://github.com/theexperiencecompany/gaia/issues/890)) ([e6c71c4](https://github.com/theexperiencecompany/gaia/commit/e6c71c4285347c134a5db6857cb46926033e97c6))
* **gmail:** inbox summary tool, body normalization, and agent docs ([#783](https://github.com/theexperiencecompany/gaia/issues/783)) ([0edf4a4](https://github.com/theexperiencecompany/gaia/commit/0edf4a4e9e705e337d52cb6502c184da4d3d1144))
* **mobile:** unified streaming tool chain with subagent + HIL visibility, card contract sweep ([#1098](https://github.com/theexperiencecompany/gaia/issues/1098)) ([0924ce2](https://github.com/theexperiencecompany/gaia/commit/0924ce2e77dfab5643e719e379cf7892de33240e))
* **observability:** wide-event enforcement across all surfaces — evlog gates, Babel bots scanner, min-score rework, gate simplification ([#884](https://github.com/theexperiencecompany/gaia/issues/884)) ([5040dca](https://github.com/theexperiencecompany/gaia/commit/5040dca5373f11f28394d234469e4d1c3cd6fb45))


### Bug Fixes

* **agents:** root-cause fixes for Telegram reply quality, memory hygiene, executor grounding and bot sessions ([#1094](https://github.com/theexperiencecompany/gaia/issues/1094)) ([11995af](https://github.com/theexperiencecompany/gaia/commit/11995af04d752a6025d4c7d4ec998138ecaf0f95))
* **api:** drop removed ast aliases so config schema dump works on Python 3.12+ ([#878](https://github.com/theexperiencecompany/gaia/issues/878)) ([beebc92](https://github.com/theexperiencecompany/gaia/commit/beebc92c7b97487dcbc8ff5004932c43b3e45281))
* **bots:** ship the grpc peer deps the photon sdk resolves at runtime ([#1049](https://github.com/theexperiencecompany/gaia/issues/1049)) ([f0e211b](https://github.com/theexperiencecompany/gaia/commit/f0e211bfa412c61b70ad2ccae31b740ba51ecdb8))
* **bots:** stop the imessage bundle colliding on createRequire ([#1048](https://github.com/theexperiencecompany/gaia/issues/1048)) ([dc94d99](https://github.com/theexperiencecompany/gaia/commit/dc94d9956fe0909c4e5527b9929a5dba01270c4d))
* **bots:** stop truncating replies and losing bubbles; one splitter for message breaks ([#1051](https://github.com/theexperiencecompany/gaia/issues/1051)) ([c542095](https://github.com/theexperiencecompany/gaia/commit/c5420959cecab7a55fdf7f7879aa0fd827189461))
* **ci:** publish versioned imessage bot images so the deploy can pin them ([#1050](https://github.com/theexperiencecompany/gaia/issues/1050)) ([19ec4c1](https://github.com/theexperiencecompany/gaia/commit/19ec4c114280bf850985af7729ca9352ddafe835))
* **ci:** register bot projects as docker releases so they get immutable tags ([#1011](https://github.com/theexperiencecompany/gaia/issues/1011)) ([2b1d208](https://github.com/theexperiencecompany/gaia/commit/2b1d2087b17fae78c7ce26b17309a36528fb7875))
* **quality:** repair lint errors blocking the PR quality gate ([#870](https://github.com/theexperiencecompany/gaia/issues/870)) ([d4b5605](https://github.com/theexperiencecompany/gaia/commit/d4b56055eb6e3e938f2dd2e85ba36c28f7d2bdce))
* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))
* **security:** remediate audited SSRF/IDOR/auth/webhook findings across the monorepo ([#848](https://github.com/theexperiencecompany/gaia/issues/848)) ([13f36fc](https://github.com/theexperiencecompany/gaia/commit/13f36fc07485d47b99f68d9e9e8b291d6aa1101c))
* **workflows:** JSON-safe tool payloads, reschedule-safe scheduled fires, break-sentinel variants ([#1067](https://github.com/theexperiencecompany/gaia/issues/1067)) ([0aa3d54](https://github.com/theexperiencecompany/gaia/commit/0aa3d54dd8ef0655fbd8a624fa315bcd8a1cb3a8))


### Performance Improvements

* **cache:** keep the prompt prefix stable so conversations actually hit the provider cache ([#1025](https://github.com/theexperiencecompany/gaia/issues/1025)) ([a44916d](https://github.com/theexperiencecompany/gaia/commit/a44916ddbf70ef6b1e605d20dcf91eb2049a4264))
* **ci:** PR gate 13.4m→8.9m; parallel gate-safe master docker phase; GHCR registry layer cache ([#1064](https://github.com/theexperiencecompany/gaia/issues/1064)) ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))
* Docker layer cache moves from type=gha to GHCR type=registry ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))


### Reverts

* .next/cache seeding into the docker-web context (9a49586ca + ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))

## [1.5.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.4.1...bots-v1.5.0) (2026-07-03)


### Features

* **logging:** greppable subsystem prefixes + structured wide events ([#815](https://github.com/theexperiencecompany/gaia/issues/815)) ([b4fca50](https://github.com/theexperiencecompany/gaia/commit/b4fca508e9a0bcb559c89d1d57bafde82b04e3f2))
* **workflow:** deliver results into linked platform chats as real messages ([#827](https://github.com/theexperiencecompany/gaia/issues/827)) ([02d3c30](https://github.com/theexperiencecompany/gaia/commit/02d3c301a8f144e6fd4e69d408e4eba2d2a99fe0))

## [1.4.1](https://github.com/theexperiencecompany/gaia/compare/bots-v1.4.0...bots-v1.4.1) (2026-06-21)


### Bug Fixes

* **bots:** copy pnpm patches into Docker build context ([#770](https://github.com/theexperiencecompany/gaia/issues/770)) ([66a4f43](https://github.com/theexperiencecompany/gaia/commit/66a4f43b0428d9a161f78876bfdd60b2a2019bc1))
* **whatsapp:** send template fallback on any free-form failure ([#790](https://github.com/theexperiencecompany/gaia/issues/790)) ([ca73bab](https://github.com/theexperiencecompany/gaia/commit/ca73babc2c6ef0db575da2793bb318ee50560c97))

## [1.4.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.3.0...bots-v1.4.0) (2026-06-12)


### Features

* **api:** add notification agent tools ([#662](https://github.com/theexperiencecompany/gaia/issues/662)) ([82ca761](https://github.com/theexperiencecompany/gaia/commit/82ca761b59df444dcfc5dca5c250e945621f2420))
* **bots:** add structured lifecycle and event logging ([#625](https://github.com/theexperiencecompany/gaia/issues/625)) ([7b76163](https://github.com/theexperiencecompany/gaia/commit/7b76163bd8a8a78b83a77ade8a77fd59ee25f9a4))
* **bots:** add structured lifecycle and event logging ([#625](https://github.com/theexperiencecompany/gaia/issues/625)) ([#626](https://github.com/theexperiencecompany/gaia/issues/626)) ([8b417b4](https://github.com/theexperiencecompany/gaia/commit/8b417b462f35cc0a95d6848118961afc79329c72))
* **bots:** direct bot endpoints with shared BotServer ([#627](https://github.com/theexperiencecompany/gaia/issues/627)) ([357ad28](https://github.com/theexperiencecompany/gaia/commit/357ad289a9d05c19ed63e3a3dc8dc6c48e6b318c))
* **bots:** WhatsApp + Telegram media & voice support, with cross-cutting bot and API fixes ([#688](https://github.com/theexperiencecompany/gaia/issues/688)) ([80c67cc](https://github.com/theexperiencecompany/gaia/commit/80c67cc388403860b457674b7519c29903bc151c))
* deliver agent-generated files to bot users + docgen skill migration ([#734](https://github.com/theexperiencecompany/gaia/issues/734)) ([b71c062](https://github.com/theexperiencecompany/gaia/commit/b71c062054c62e6809651081c858d9bb9b484928))
* RabbitMQ outbound delivery to bots + self-managing agent workspace ([#729](https://github.com/theexperiencecompany/gaia/issues/729)) ([a02b1fd](https://github.com/theexperiencecompany/gaia/commit/a02b1fdd40c29e2893335f5e6838f856d7fb9950))
* **web:** landing page copy, navbar, and comparison grid overhaul ([#674](https://github.com/theexperiencecompany/gaia/issues/674)) ([7e2062d](https://github.com/theexperiencecompany/gaia/commit/7e2062da2ba0f5c9a3fc082bf8abc061c8348f36))


### Bug Fixes

* **bots:** address CodeRabbit review comments ([7599de7](https://github.com/theexperiencecompany/gaia/commit/7599de753168257777bf117421a99ae86ffd0f63))
* platform-aware markdown formatting and OpenUI gating ([#647](https://github.com/theexperiencecompany/gaia/issues/647)) ([82de0e2](https://github.com/theexperiencecompany/gaia/commit/82de0e205b466784d3d4d20de4f1715a7ecc7f02))
* **security:** patch 6 high-confidence vulnerabilities from audit ([#656](https://github.com/theexperiencecompany/gaia/issues/656)) ([a24cf7d](https://github.com/theexperiencecompany/gaia/commit/a24cf7d1d0c8d037f23457da23450e76916ca11b))
* **sonar:** resolve SonarQube quality-gate findings for develop→master ([#738](https://github.com/theexperiencecompany/gaia/issues/738)) ([af0be97](https://github.com/theexperiencecompany/gaia/commit/af0be97dcebf3ef7f307d4172123aa47a4c8905a))
* **whatsapp:** deterministic typing indicator and welcome message ([#643](https://github.com/theexperiencecompany/gaia/issues/643)) ([83f42c3](https://github.com/theexperiencecompany/gaia/commit/83f42c395d1dd2f8584b625d5cbb72484d29e5e1))

## [1.3.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.2.0...bots-v1.3.0) (2026-04-05)


### Features

* add tsup configuration for Discord, Slack, and Telegram bots ([3a5d164](https://github.com/theexperiencecompany/gaia/commit/3a5d1641742584b807b8d10b53c632d89f7b64e8))
* add tsup configuration for Discord, Slack, and Telegram bots ([#541](https://github.com/theexperiencecompany/gaia/issues/541)) ([67d2cc2](https://github.com/theexperiencecompany/gaia/commit/67d2cc2daffe8900fb0cac6e5707adf7ccda795e))
* **analytics:** add PostHog analytics to bots ([#599](https://github.com/theexperiencecompany/gaia/issues/599)) ([af894bf](https://github.com/theexperiencecompany/gaia/commit/af894bfe8a1bdeacbb99c6ccea487d3b8ac14554))
* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))
* **whatsapp:** integrate WhatsApp via Kapso ([#581](https://github.com/theexperiencecompany/gaia/issues/581)) ([c870d16](https://github.com/theexperiencecompany/gaia/commit/c870d16ef63cc103c6ce465cf029f17b449c91a3))


### Bug Fixes

* Build and publish bot Docker images to GHCR ([#531](https://github.com/theexperiencecompany/gaia/issues/531)) ([bcb350f](https://github.com/theexperiencecompany/gaia/commit/bcb350f2c10a8f908ccb3bafea66537851ba2745))


### Performance Improvements

* remove barrel exports for faster HMR and build times ([#569](https://github.com/theexperiencecompany/gaia/issues/569)) ([70388ff](https://github.com/theexperiencecompany/gaia/commit/70388ffb681f6910e11dfae8d005825ceee4285e))

## [1.2.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.1.0...bots-v1.2.0) (2026-02-27)


### Features

* optimize Docker images, prune unused API deps, fix landing timezone ([1fc1a46](https://github.com/theexperiencecompany/gaia/commit/1fc1a464e691a7db85937db64b7ebf1b2fdd1c21))
* optimize Docker images, prune unused API deps, fix landing timezone ([#524](https://github.com/theexperiencecompany/gaia/issues/524)) ([5acd831](https://github.com/theexperiencecompany/gaia/commit/5acd8313e1067a22da66d5bb90dcf2ff545ae9b7))


### Bug Fixes

* Adjust ownership and permissions in Dockerfiles for better user access ([99637d6](https://github.com/theexperiencecompany/gaia/commit/99637d68c58cff970b7e7f3fbd9c1f38712ea109))
* update package dependencies and add new cloudflare config files ([#507](https://github.com/theexperiencecompany/gaia/issues/507)) ([ae0fccd](https://github.com/theexperiencecompany/gaia/commit/ae0fccd9853ad0582b491e9a2f5d5f6e06faa136))
* update package dependencies and add new cloudflare configuration files ([7ff4a3c](https://github.com/theexperiencecompany/gaia/commit/7ff4a3c1b189ff59573928d94925afeb1a761214))

## [1.1.0](https://github.com/theexperiencecompany/gaia/compare/bots-v1.0.0...bots-v1.1.0) (2026-02-23)


### Features

* Add Bots, CLI, Added skills in codebase ([#487](https://github.com/theexperiencecompany/gaia/issues/487)) ([206675b](https://github.com/theexperiencecompany/gaia/commit/206675bf79e41da50e9f1870e854783a22dee785))
* add Discord DM support and NEW_MESSAGE_BREAK handling ([735fcc3](https://github.com/theexperiencecompany/gaia/commit/735fcc3c6705778d185584afa155886aaae4f07b))
* Add integration status to API responses and display it in bot settings, fetching all user integrations. ([7153447](https://github.com/theexperiencecompany/gaia/commit/71534470e10e41e4c04db227e8adfd5e2a4e947f))
* Add Telegram bot, enhance platform linking with user profile data, and centralize bot command documentation. ([d8a3b55](https://github.com/theexperiencecompany/gaia/commit/d8a3b55da6c97403d196a193eb92b725ced656be))
* **bots:** Enhance Discord bot with rotating presence, DM welcome message, and context menu commands ([29ed4b7](https://github.com/theexperiencecompany/gaia/commit/29ed4b77a377e0be9fa7836da9295a188285635b))
* **bots:** implement comprehensive bot platform integrations ([287e62c](https://github.com/theexperiencecompany/gaia/commit/287e62c3731f2edd4e5ef606a10ca16b58ac195f))
* **bots:** implement security hardening and UX enhancements ([d93e3c4](https://github.com/theexperiencecompany/gaia/commit/d93e3c42af1e79b79db1acdaab3c1b9f43d6608a))
* **bots:** remove test targets from Discord, Slack, and Telegram bot configurations; add bots-e2e package and project configurations ([63e6ef4](https://github.com/theexperiencecompany/gaia/commit/63e6ef470f73f3837ab24df756ab8ffcc587e363))
* Enhance bot streaming stability and implementation, add Discord bot landing page, and update bot documentation. ([82024be](https://github.com/theexperiencecompany/gaia/commit/82024be147391761b2f6f88168d77d9e0739eb61))
* Enhance Discord auth command with deferral and existing link check, and update conversation URL paths from `/chat/` to `/c/`. ([236f9f4](https://github.com/theexperiencecompany/gaia/commit/236f9f4b9b0cfa5e7a0402abe2df4215e1b7d225))
* enhance message handling in bots to support dynamic updates and new message breaks ([e3e270b](https://github.com/theexperiencecompany/gaia/commit/e3e270b67153fd8b77190f0c09c3d326299cbfc3))
* Implement bot API key authentication middleware and add Discord help and settings commands. ([a5549e9](https://github.com/theexperiencecompany/gaia/commit/a5549e9ee16a7686c96cba365cbb28b75bce5d46))
* implement centralized bot configuration with Infisical secret injection and consolidate `.env.example` files. ([fb8c3ad](https://github.com/theexperiencecompany/gaia/commit/fb8c3add4ca372c2abd2e1dcbfbb629798878a41))
* Implement secure platform linking using link tokens and enhance WorkOS SSO with return URL handling. ([d0b1caf](https://github.com/theexperiencecompany/gaia/commit/d0b1caf7b72716d24ee740abdf2dca2eee1c7923))
* Improve docs structure and styling ([#489](https://github.com/theexperiencecompany/gaia/issues/489)) ([3a93bab](https://github.com/theexperiencecompany/gaia/commit/3a93bab27e25bd58401aedc3ab8a4f1d55f2974b))
* Improve docs structure and styling ([#489](https://github.com/theexperiencecompany/gaia/issues/489)) ([#490](https://github.com/theexperiencecompany/gaia/issues/490)) ([17c9475](https://github.com/theexperiencecompany/gaia/commit/17c94755e9f4b1160ff469eb166f5f042baa96da))
* integrate bots into Nx, CI pipeline, and release system ([4a4019b](https://github.com/theexperiencecompany/gaia/commit/4a4019b381eec943a0f79538a032df8719946431))
* Introduce `/stop` and `/unlink` bot commands with supporting API endpoint and documentation updates. ([eabf7e7](https://github.com/theexperiencecompany/gaia/commit/eabf7e72844dc0ea59170ec8c77f9580ccdf99ce))
* Introduce initial implementations for Discord, Slack, and Telegram bots with supporting API endpoints and shared utilities. ([08f3b55](https://github.com/theexperiencecompany/gaia/commit/08f3b55cbd36771c212a15787f8ab3b882d3d15d))
* Introducing GAIA bots ([#485](https://github.com/theexperiencecompany/gaia/issues/485)) ([c47c6b8](https://github.com/theexperiencecompany/gaia/commit/c47c6b839484181a0b465b87a11261ed4e83cc70))
* Public Integrations and MCP with Marketplace page ([#430](https://github.com/theexperiencecompany/gaia/issues/430)) ([1ba6055](https://github.com/theexperiencecompany/gaia/commit/1ba6055f8d81c223d33ffc89d0ece1a6d28fa74b))
* remove weather and search commands from Discord, Slack, Telegram, and WhatsApp bots. ([e21e46a](https://github.com/theexperiencecompany/gaia/commit/e21e46ae566f92372e4705e95713c77546f9833b))
* serialize Telegram message updates, improve Markdown parsing error handling, and refine streaming message break logic ([47390ec](https://github.com/theexperiencecompany/gaia/commit/47390ec2e7a277a2b7cf331f322636c2fac90842))


### Bug Fixes

* **bots:** add public context restriction, mention stripping, and rate limit UX ([ac553fb](https://github.com/theexperiencecompany/gaia/commit/ac553fbc71fcd4f550e27fedf65a07bd9802816a))
* **bots:** Comprehensive audit — fix deployment, security, and functional bugs ([e83a7b7](https://github.com/theexperiencecompany/gaia/commit/e83a7b7b590c512827541567c94c4d12797aef8c))
* implement /new command and resolve Discord bot timeout issues ([eab9872](https://github.com/theexperiencecompany/gaia/commit/eab9872fb530aaf255d379d741c287e5357673b5))
* remove streaming thinking... in discord. ([aa9ce8e](https://github.com/theexperiencecompany/gaia/commit/aa9ce8e28d657ab65c9939a30e4d0979b9c2674d))
* update docker build command to include missing image tag ([e5298cd](https://github.com/theexperiencecompany/gaia/commit/e5298cd8d4ec9870f5af915bd91b8d056f1bd2f7))
* update docker build command to include missing image tag ([#500](https://github.com/theexperiencecompany/gaia/issues/500)) ([95a9323](https://github.com/theexperiencecompany/gaia/commit/95a932314bf6de615511cdf62f9f57dcaf7666af))
* update docker build commands for discord, slack, and telegram bots ([0aef2da](https://github.com/theexperiencecompany/gaia/commit/0aef2dada30ad51c43e6594452b4c2a2ac9ecbf6))
