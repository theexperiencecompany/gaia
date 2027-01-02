# Changelog

## [0.29.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.28.0...api-v0.29.0) (2027-01-02)


### Features

* **account:** a deleted account is locked, and can be restored for 14 days ([#2660](https://github.com/theexperiencecompany/gaia/issues/2660)) ([46e9fe7](https://github.com/theexperiencecompany/gaia/commit/46e9fe77bede234472901b92424b48835b56333b))
* **account:** erasing an account is one retryable operation, not a script ([#2659](https://github.com/theexperiencecompany/gaia/issues/2659)) ([7607164](https://github.com/theexperiencecompany/gaia/commit/76071648f1fda0429e5d2758a7db5aeea21cdc18))
* **agents:** GAIA talks as its round mascot instead of reciting a myth ([#2878](https://github.com/theexperiencecompany/gaia/issues/2878)) ([6b355f1](https://github.com/theexperiencecompany/gaia/commit/6b355f11914bc766f16989a2225a200127a80e3c))
* **agents:** work survives a crash, and no tool call acts twice ([#2995](https://github.com/theexperiencecompany/gaia/issues/2995)) ([c45d8c8](https://github.com/theexperiencecompany/gaia/commit/c45d8c8dfe09e9a94a61ee558826687cfb6d717a))
* **analytics:** each day's use is counted without a user id ([#2663](https://github.com/theexperiencecompany/gaia/issues/2663)) ([238f3d1](https://github.com/theexperiencecompany/gaia/commit/238f3d1a5cf8a1ae8f8784b07a277886d3d38ae2))
* **api:** each person can have their own GAIA, and the phone knows what to open a new chat on ([#2783](https://github.com/theexperiencecompany/gaia/issues/2783)) ([a3d8630](https://github.com/theexperiencecompany/gaia/commit/a3d863092dd38144b0bb659a56dd71fa755303cf))
* **api:** stop anything GAIA is running, from any chat ([#2776](https://github.com/theexperiencecompany/gaia/issues/2776)) ([0f8d0a0](https://github.com/theexperiencecompany/gaia/commit/0f8d0a036673d1aa8639b891ceb1ccaeee40e385))
* **api:** the desktop app signs in with an emailed code, or straight with Google ([#2755](https://github.com/theexperiencecompany/gaia/issues/2755)) ([36b90c4](https://github.com/theexperiencecompany/gaia/commit/36b90c4206f66157c7e6ee238c4b72742db34793))
* **auth:** GAIA's own login card on the web, shared with the desktop app ([#2771](https://github.com/theexperiencecompany/gaia/issues/2771)) ([5ffafdd](https://github.com/theexperiencecompany/gaia/commit/5ffafdd6c962d66550ad73e16af441e5227e3d25))
* **bots:** a Slack or Discord account is linked by the person who started it ([#2589](https://github.com/theexperiencecompany/gaia/issues/2589)) ([7f8954e](https://github.com/theexperiencecompany/gaia/commit/7f8954e9bf28f79e50a3b2db3f6f2c4be4839341))
* **bots:** bots read what they owe from Postgres, not RabbitMQ ([#3060](https://github.com/theexperiencecompany/gaia/issues/3060)) ([f5d2fd3](https://github.com/theexperiencecompany/gaia/commit/f5d2fd38ff0469378d2c06d5b482ce4518314863))
* **briefs:** every app with news is said, and a day is quiet only when nothing changed ([#2283](https://github.com/theexperiencecompany/gaia/issues/2283)) ([b30880d](https://github.com/theexperiencecompany/gaia/commit/b30880d786bffa394ee56629380e64aa8b79d42f))
* **briefs:** every app with news is said, and a day is quiet only when nothing changed ([#2283](https://github.com/theexperiencecompany/gaia/issues/2283)) ([b30880d](https://github.com/theexperiencecompany/gaia/commit/b30880d786bffa394ee56629380e64aa8b79d42f))
* **briefs:** explain instead of echoing titles, and split what needs you from what does not ([#2303](https://github.com/theexperiencecompany/gaia/issues/2303)) ([095a57e](https://github.com/theexperiencecompany/gaia/commit/095a57e4586dc2b71885daac12caf4b383a3fd42))
* **briefs:** explain instead of echoing titles, and split what needs you from what does not ([#2303](https://github.com/theexperiencecompany/gaia/issues/2303)) ([095a57e](https://github.com/theexperiencecompany/gaia/commit/095a57e4586dc2b71885daac12caf4b383a3fd42))
* **briefs:** nothing is dropped by count, and unseen news lasts a week ([#2284](https://github.com/theexperiencecompany/gaia/issues/2284)) ([6898b25](https://github.com/theexperiencecompany/gaia/commit/6898b25cb7fa2c6cfc4f69d091a93dae27c50ed6))
* **briefs:** nothing is dropped by count, and unseen news lasts a week ([#2284](https://github.com/theexperiencecompany/gaia/issues/2284)) ([6898b25](https://github.com/theexperiencecompany/gaia/commit/6898b25cb7fa2c6cfc4f69d091a93dae27c50ed6))
* **briefs:** rank app records in code, merge one thing seen in two apps, and say each item's own word ([#2353](https://github.com/theexperiencecompany/gaia/issues/2353)) ([dd034e3](https://github.com/theexperiencecompany/gaia/commit/dd034e308da778c0176a9bd336892b2766cf6a39))
* **briefs:** rank app records in code, merge one thing seen in two apps, and say each item's own word ([#2353](https://github.com/theexperiencecompany/gaia/issues/2353)) ([dd034e3](https://github.com/theexperiencecompany/gaia/commit/dd034e308da778c0176a9bd336892b2766cf6a39))
* **briefs:** say what changed since yesterday; a long line never costs the brief ([#2317](https://github.com/theexperiencecompany/gaia/issues/2317)) ([53829db](https://github.com/theexperiencecompany/gaia/commit/53829dba4a2b9707ab31c77a6a5acee39507cb28))
* **briefs:** say what changed since yesterday; a long line never costs the brief ([#2317](https://github.com/theexperiencecompany/gaia/issues/2317)) ([53829db](https://github.com/theexperiencecompany/gaia/commit/53829dba4a2b9707ab31c77a6a5acee39507cb28))
* **briefs:** the user tells GAIA how to read each app: stop showing X, only DMs, I've handled Y ([#2354](https://github.com/theexperiencecompany/gaia/issues/2354)) ([061b5f5](https://github.com/theexperiencecompany/gaia/commit/061b5f54fd6856c1ba3a9d9595e816ffddba3676))
* **briefs:** the user tells GAIA how to read each app: stop showing X, only DMs, I've handled Y ([#2354](https://github.com/theexperiencecompany/gaia/issues/2354)) ([061b5f5](https://github.com/theexperiencecompany/gaia/commit/061b5f54fd6856c1ba3a9d9595e816ffddba3676))
* **browser:** GAIA attaches the user's files on websites, asking first ([#2931](https://github.com/theexperiencecompany/gaia/issues/2931)) ([e9fbda7](https://github.com/theexperiencecompany/gaia/commit/e9fbda70b7985cec4e51bea366a930a4e8a795da))
* **browser:** GAIA fills several forms at once, each in its own browser, with one review ([#3153](https://github.com/theexperiencecompany/gaia/issues/3153)) ([dbe642b](https://github.com/theexperiencecompany/gaia/commit/dbe642b2c957ae393f26fd03fb10c76bb3d51e18))
* **browser:** GAIA keeps the files a website gives it to download ([#2934](https://github.com/theexperiencecompany/gaia/issues/2934)) ([2137f6b](https://github.com/theexperiencecompany/gaia/commit/2137f6b454810b5f7525d0e09e0678563a83e4e9))
* **browser:** run PDFs, page reading and live browsers on Cloudflare, one switch per job ([#2815](https://github.com/theexperiencecompany/gaia/issues/2815)) ([882938b](https://github.com/theexperiencecompany/gaia/commit/882938b908f842657c36dbc41acd94e2d0400d32))
* **browser:** the live view works like a real browser, and pasting never crosses users ([#2812](https://github.com/theexperiencecompany/gaia/issues/2812)) ([92bb9ba](https://github.com/theexperiencecompany/gaia/commit/92bb9ba3f1da6c6d90e4ca844d26e3a57396ad19))
* **chat:** bash tool calls show their program's logo and mark failures by exit code ([#2028](https://github.com/theexperiencecompany/gaia/issues/2028)) ([2cd81be](https://github.com/theexperiencecompany/gaia/commit/2cd81be4af821f66a37b762b9d6a8f35e0607596))
* **chat:** temporary chats GAIA never learns from and deletes when they end ([#2946](https://github.com/theexperiencecompany/gaia/issues/2946)) ([eb392fe](https://github.com/theexperiencecompany/gaia/commit/eb392fe51113120eb6791a2c2fb94bafbf3026a5))
* **connectors:** 29 more services connect with the user's own API key ([#2906](https://github.com/theexperiencecompany/gaia/issues/2906)) ([6dec276](https://github.com/theexperiencecompany/gaia/commit/6dec276c280c02be8c246aa95d55f38c30ff7b07))
* **connectors:** connect any CLI, REST API or SDK as an integration, on Cloud and self-host ([#2036](https://github.com/theexperiencecompany/gaia/issues/2036)) ([d297804](https://github.com/theexperiencecompany/gaia/commit/d29780420b17fa3169cb9e21fa4a3423097013cd))
* **desktop:** connecting an app goes through GAIA's own connect page ([#2585](https://github.com/theexperiencecompany/gaia/issues/2585)) ([8dea40c](https://github.com/theexperiencecompany/gaia/commit/8dea40cee21907e542af70a429fb8539b858d94f))
* **email:** broadcasts go to an audience a little at a time, once each ([#2802](https://github.com/theexperiencecompany/gaia/issues/2802)) ([b4d05ed](https://github.com/theexperiencecompany/gaia/commit/b4d05edf94b12cdc5c43e6964eae4bb0b9f8c6b1))
* **email:** count the visits each kind of email brings back ([#2769](https://github.com/theexperiencecompany/gaia/issues/2769)) ([c738c55](https://github.com/theexperiencecompany/gaia/commit/c738c55b0162d692dd48f0c7039fcf32f477fb8d))
* **email:** every email is retried and sent once, through Resend or Cloudflare ([#2745](https://github.com/theexperiencecompany/gaia/issues/2745)) ([93c8e31](https://github.com/theexperiencecompany/gaia/commit/93c8e31b6d1f0c9b86d008c680153a838021cd09))
* **email:** news and offers have their own switch ([#2801](https://github.com/theexperiencecompany/gaia/issues/2801)) ([3b31e4b](https://github.com/theexperiencecompany/gaia/commit/3b31e4bd73ddb19207072d33a037e8c2df02b046))
* **email:** people choose which emails they get ([#2762](https://github.com/theexperiencecompany/gaia/issues/2762)) ([2de1ac9](https://github.com/theexperiencecompany/gaia/commit/2de1ac9595c99c8bca5e3d3fd4014b7861bee7c9))
* **evals:** compare two builds by success first, then by what they really cost ([#2591](https://github.com/theexperiencecompany/gaia/issues/2591)) ([8f6a416](https://github.com/theexperiencecompany/gaia/commit/8f6a416eca600c5b7461cf9f59bdee76099985c7))
* **evals:** the bench asks GAIA about a calendar ([#2749](https://github.com/theexperiencecompany/gaia/issues/2749)) ([058425f](https://github.com/theexperiencecompany/gaia/commit/058425f442ba8b88b71f690ed002eef33d9cf42b))
* GAIA can wear the Experience cap ([#2865](https://github.com/theexperiencecompany/gaia/issues/2865)) ([8e96989](https://github.com/theexperiencecompany/gaia/commit/8e9698991bcf8b914b4ca472ba06ec4195d433a5))
* give GAIA a character, and honest answers about itself and your data ([#2814](https://github.com/theexperiencecompany/gaia/issues/2814)) ([eb92ac7](https://github.com/theexperiencecompany/gaia/commit/eb92ac79d29873078ca3f30051ef32b2494d9b23))
* **hil:** asks are written from facts and sent right away; a reply answers what it was asked ([#2330](https://github.com/theexperiencecompany/gaia/issues/2330)) ([0376d4f](https://github.com/theexperiencecompany/gaia/commit/0376d4f7785a33b60898b30e69f77f07e64904e3))
* **hil:** tell analytics why GAIA asked, what the judge said, and why a tool is guarded ([#3125](https://github.com/theexperiencecompany/gaia/issues/3125)) ([8744375](https://github.com/theexperiencecompany/gaia/commit/8744375877d7388725435d7657ac32156555ae39))
* **integrations:** 103 companies' own MCP servers, connected in one click ([#2904](https://github.com/theexperiencecompany/gaia/issues/2904)) ([713d52c](https://github.com/theexperiencecompany/gaia/commit/713d52c435f6b95420bd68c4f274c0cdce555f45))
* **integrations:** 967 more companies' own MCP servers, from the Claude, ChatGPT and Cursor directories ([#2913](https://github.com/theexperiencecompany/gaia/issues/2913)) ([56d13af](https://github.com/theexperiencecompany/gaia/commit/56d13af9f1c8e342d3fa8e06e6fd4b6c3be530da))
* **integrations:** a connection is finished by the person who started it ([#2578](https://github.com/theexperiencecompany/gaia/issues/2578)) ([a7fd24c](https://github.com/theexperiencecompany/gaia/commit/a7fd24cc57a23b3853d9e5ff393c47a3197c74d0))
* **integrations:** about 2,000 more Composio apps, each in its own category with a plain description ([#2905](https://github.com/theexperiencecompany/gaia/issues/2905)) ([279bd3f](https://github.com/theexperiencecompany/gaia/commit/279bd3f592bd20680fd9869263a15a65af3bb9d3))
* **integrations:** one marketplace, with published apps in it, reviewed for safety ([#3054](https://github.com/theexperiencecompany/gaia/issues/3054)) ([0231e47](https://github.com/theexperiencecompany/gaia/commit/0231e4795dc5508d4559229b86de2b4ff852a8ac))
* **integrations:** your apps on one page, a marketplace of category panels, in the app too ([#2903](https://github.com/theexperiencecompany/gaia/issues/2903)) ([3ca0752](https://github.com/theexperiencecompany/gaia/commit/3ca0752b694aa1e04116f1892367896602bd7ab7))
* **ledger:** every paid model call is recorded once, at its true price ([#2621](https://github.com/theexperiencecompany/gaia/issues/2621)) ([5fb255b](https://github.com/theexperiencecompany/gaia/commit/5fb255b10be9600c053ad0911ec0a8bec36ca486))
* **mail:** route Inbox desk work across connected apps ([#2478](https://github.com/theexperiencecompany/gaia/issues/2478)) ([a7b4c30](https://github.com/theexperiencecompany/gaia/commit/a7b4c3036e07f6badae818d3eea5bfdd4060cd43))
* **marketplace:** a written page for 2,947 apps, open to search, stored once per release ([#2930](https://github.com/theexperiencecompany/gaia/issues/2930)) ([ac59474](https://github.com/theexperiencecompany/gaia/commit/ac59474cf2ce65d8d43d3d9d9c73837321009658))
* **marketplace:** each app page links similar apps, matched by what they do ([#3039](https://github.com/theexperiencecompany/gaia/issues/3039)) ([1dc08a6](https://github.com/theexperiencecompany/gaia/commit/1dc08a6cb2443801785c57eaed162a7277dd8f75))
* **marketplace:** the last 81 apps get a written page ([#3047](https://github.com/theexperiencecompany/gaia/issues/3047)) ([7e77461](https://github.com/theexperiencecompany/gaia/commit/7e77461f26ee07a3ab412ccef112d9f0f8687522))
* **marketplace:** the public marketplace lists every app, each with its own page ([#2914](https://github.com/theexperiencecompany/gaia/issues/2914)) ([577e331](https://github.com/theexperiencecompany/gaia/commit/577e331d77b767abced010c5c06e49f0ca36ddbf))
* **memory:** bring memories over from ChatGPT and Claude ([#2920](https://github.com/theexperiencecompany/gaia/issues/2920)) ([a0c56ae](https://github.com/theexperiencecompany/gaia/commit/a0c56ae35b03a94723078eb4bd54640f926d75fa))
* **memory:** build chat search from the conversation log ([#2557](https://github.com/theexperiencecompany/gaia/issues/2557)) ([7c421de](https://github.com/theexperiencecompany/gaia/commit/7c421de6b5731c00fbf57bac58f2b3ee09769128))
* **memory:** close what is done and merge what is stored twice ([#2531](https://github.com/theexperiencecompany/gaia/issues/2531)) ([cc2ca50](https://github.com/theexperiencecompany/gaia/commit/cc2ca500ede7a9244462c00b5638c6c8d2e70548))
* **memory:** keep what happened to the user, and find what they said ([#2529](https://github.com/theexperiencecompany/gaia/issues/2529)) ([c53ae3b](https://github.com/theexperiencecompany/gaia/commit/c53ae3be1553db4a950edc8a2f73d1f716a6093f))
* **memory:** learn what the user keeps doing ([#2532](https://github.com/theexperiencecompany/gaia/issues/2532)) ([29e44c4](https://github.com/theexperiencecompany/gaia/commit/29e44c4cd7744007e682bcc4f9b25a292a282410))
* **memory:** look back by date, and look things up in half the time ([#2530](https://github.com/theexperiencecompany/gaia/issues/2530)) ([9783c6f](https://github.com/theexperiencecompany/gaia/commit/9783c6f0968629c4052909c477d75aa3a2fd624b))
* **mobile:** a phone signed in with Apple or Google is a linked phone ([#2599](https://github.com/theexperiencecompany/gaia/issues/2599)) ([a95fe21](https://github.com/theexperiencecompany/gaia/commit/a95fe21fbed4a4c474ed69ce4b894bf3d9eb431d))
* **mobile:** buy GAIA Pro in the iPhone app ([#2710](https://github.com/theexperiencecompany/gaia/issues/2710)) ([26c8fc1](https://github.com/theexperiencecompany/gaia/commit/26c8fc11dab4905691ee60ef11654c26ac1b46f1))
* **mobile:** GAIA gets to know a new person on the phone ([#2596](https://github.com/theexperiencecompany/gaia/issues/2596)) ([2bec0cf](https://github.com/theexperiencecompany/gaia/commit/2bec0cfda59ece31d801fb106b62c72cab470732))
* **mobile:** rebuild the phone app on the web app's shared chat and cards ([#2507](https://github.com/theexperiencecompany/gaia/issues/2507)) ([bdeab84](https://github.com/theexperiencecompany/gaia/commit/bdeab842d7b77690f309ce7bac3e5b3d1e256fe1))
* **mobile:** test people and a pretend store, so trying the phone app takes one tap ([#2743](https://github.com/theexperiencecompany/gaia/issues/2743)) ([8a97774](https://github.com/theexperiencecompany/gaia/commit/8a97774ca0c7f3134697097b2f0ca782ea43e57e))
* **mobile:** the phone receives GAIA's notifications and opens what they are about ([#2609](https://github.com/theexperiencecompany/gaia/issues/2609)) ([334f40c](https://github.com/theexperiencecompany/gaia/commit/334f40cf5ce3e8814a9fdf7738ddb9e98c1bd5ca))
* **mobile:** the phone shows your plan, and a message without Pro is not lost ([#2699](https://github.com/theexperiencecompany/gaia/issues/2699)) ([609c57d](https://github.com/theexperiencecompany/gaia/commit/609c57d1252835a49652c01747a5c5104cf922ef))
* **notifications:** the phone is one of the places GAIA messages you, never an extra copy ([#2595](https://github.com/theexperiencecompany/gaia/issues/2595)) ([4a59c85](https://github.com/theexperiencecompany/gaia/commit/4a59c854e386c568d29e7caee438c15a06249599))
* **notifications:** the phone rings for a chat only while nobody has read it ([#2606](https://github.com/theexperiencecompany/gaia/issues/2606)) ([caf6ad9](https://github.com/theexperiencecompany/gaia/commit/caf6ad9c057f623b7490a01c19bdd77a30356123))
* **nurture:** two recovery emails for people who never paid ([#2707](https://github.com/theexperiencecompany/gaia/issues/2707)) ([1fe82e6](https://github.com/theexperiencecompany/gaia/commit/1fe82e6733434d4c4e7b28e5aac7fd37fb6b6889))
* **observability:** every web page read logs its engine, outcome and time ([#2829](https://github.com/theexperiencecompany/gaia/issues/2829)) ([ff393b6](https://github.com/theexperiencecompany/gaia/commit/ff393b60209a981f9376243eb6e11a63ac314376))
* **onboarding:** signup answers are background for a new user, not a pitch ([#2590](https://github.com/theexperiencecompany/gaia/issues/2590)) ([d409f41](https://github.com/theexperiencecompany/gaia/commit/d409f41f0b11e8e3ca913e8978fffdbbaa3cce19))
* **onboarding:** the phone is counted as the phone, and progress follows the account ([#2592](https://github.com/theexperiencecompany/gaia/issues/2592)) ([50baee4](https://github.com/theexperiencecompany/gaia/commit/50baee429eafd8e5ee33f46fd9939de56256c2c0))
* **payments:** nobody pays two sellers unknowingly, and no Apple message is lost ([#2625](https://github.com/theexperiencecompany/gaia/issues/2625)) ([f5e27b2](https://github.com/theexperiencecompany/gaia/commit/f5e27b2e1d471bbc96039a993317b3ac49bdf7f5))
* **payments:** Pro can be bought through Apple ([#2624](https://github.com/theexperiencecompany/gaia/issues/2624)) ([1097203](https://github.com/theexperiencecompany/gaia/commit/109720317600b43b91550e4cd154f90f4634dd49))
* **reminders:** a reminder that just fired can be put off for an hour ([#2627](https://github.com/theexperiencecompany/gaia/issues/2627)) ([ed71876](https://github.com/theexperiencecompany/gaia/commit/ed71876f879516cad1141f1626a1e8f0cfd50eba))
* run on Python 3.15 ([#2981](https://github.com/theexperiencecompany/gaia/issues/2981)) ([1c5f5e7](https://github.com/theexperiencecompany/gaia/commit/1c5f5e730b3257d04241c12a461debe7193a4ab0))
* **scouts:** every app is ok, quiet, signed out, not shared, broken or down; broken reads relearn the same morning ([#2352](https://github.com/theexperiencecompany/gaia/issues/2352)) ([e33d389](https://github.com/theexperiencecompany/gaia/commit/e33d389b356547d46f9d7de4ed36bdac5325e68e))
* **scouts:** every app is ok, quiet, signed out, not shared, broken or down; broken reads relearn the same morning ([#2352](https://github.com/theexperiencecompany/gaia/issues/2352)) ([e33d389](https://github.com/theexperiencecompany/gaia/commit/e33d389b356547d46f9d7de4ed36bdac5325e68e))
* **scouts:** learn each app by five questions in one model call; utilities are never read ([#2351](https://github.com/theexperiencecompany/gaia/issues/2351)) ([6f968c3](https://github.com/theexperiencecompany/gaia/commit/6f968c34b3b24eaada2ec60a44c6febef6ae6e70))
* **scouts:** learn each app by five questions in one model call; utilities are never read ([#2351](https://github.com/theexperiencecompany/gaia/issues/2351)) ([6f968c3](https://github.com/theexperiencecompany/gaia/commit/6f968c34b3b24eaada2ec60a44c6febef6ae6e70))
* **scouts:** one reader for every app answer: structured results, JSON, text lines and figures ([#2350](https://github.com/theexperiencecompany/gaia/issues/2350)) ([b2eb522](https://github.com/theexperiencecompany/gaia/commit/b2eb522eb50456b2b28f66774ab6234393ed3283))
* **scouts:** one reader for every app answer: structured results, JSON, text lines and figures ([#2350](https://github.com/theexperiencecompany/gaia/issues/2350)) ([b2eb522](https://github.com/theexperiencecompany/gaia/commit/b2eb522eb50456b2b28f66774ab6234393ed3283))
* **scripts:** price a change against last week's real runs ([#2894](https://github.com/theexperiencecompany/gaia/issues/2894)) ([64ef7cd](https://github.com/theexperiencecompany/gaia/commit/64ef7cd1cc310aec0b3e7e386680603789174f5d))
* **settings:** scan a QR code to connect Telegram, WhatsApp and iMessage ([#2924](https://github.com/theexperiencecompany/gaia/issues/2924)) ([ba3815c](https://github.com/theexperiencecompany/gaia/commit/ba3815c1e9568c98b1a019ac1c2062777aad403b))
* **tell:** one path for GAIA to tell the user from facts; links ride as buttons ([#2328](https://github.com/theexperiencecompany/gaia/issues/2328)) ([ca1da32](https://github.com/theexperiencecompany/gaia/commit/ca1da328581eea58f236bf13792ac5caae68fdf4))
* **tell:** one path for GAIA to tell the user from facts; links ride as buttons ([#2328](https://github.com/theexperiencecompany/gaia/issues/2328)) ([ca1da32](https://github.com/theexperiencecompany/gaia/commit/ca1da328581eea58f236bf13792ac5caae68fdf4))
* **todos:** a mail thread with no reply owed expires a week after its last email ([#2286](https://github.com/theexperiencecompany/gaia/issues/2286)) ([a1400b5](https://github.com/theexperiencecompany/gaia/commit/a1400b5425450461488e3966a437e10e2acf3fa7))
* **todos:** a mail thread with no reply owed expires a week after its last email ([#2286](https://github.com/theexperiencecompany/gaia/issues/2286)) ([a1400b5](https://github.com/theexperiencecompany/gaia/commit/a1400b5425450461488e3966a437e10e2acf3fa7))
* **web:** light mode, on colours named by their job ([#2492](https://github.com/theexperiencecompany/gaia/issues/2492)) ([4487de1](https://github.com/theexperiencecompany/gaia/commit/4487de1c8549d904387aab9acf865c23124ae276))
* **web:** new website with GAIA the mascot, one button look and one empty screen ([#2840](https://github.com/theexperiencecompany/gaia/issues/2840)) ([f99c64d](https://github.com/theexperiencecompany/gaia/commit/f99c64d0f21457185af9a10bc218f7bff5834279))
* **web:** someone who bought Pro through Apple sees who charges them ([#2698](https://github.com/theexperiencecompany/gaia/issues/2698)) ([304b9b2](https://github.com/theexperiencecompany/gaia/commit/304b9b2908a9039f89be3706d6cd9e0b6f31968f))
* **web:** the user's own GAIA lives in web chat ([#2869](https://github.com/theexperiencecompany/gaia/issues/2869)) ([5aa357d](https://github.com/theexperiencecompany/gaia/commit/5aa357df9f52b9ceabd380d09374ee74652ab5dd))


### Bug Fixes

* **agents:** "what needs me today" reads the week's mail, not only today's ([#2726](https://github.com/theexperiencecompany/gaia/issues/2726)) ([fcd641a](https://github.com/theexperiencecompany/gaia/commit/fcd641a660b1f43a8681100619e8825e6dc24a8a))
* **agents:** a finished chat no longer stays in memory ([#2953](https://github.com/theexperiencecompany/gaia/issues/2953)) ([d28c40b](https://github.com/theexperiencecompany/gaia/commit/d28c40b8ffae1c8faa7a42c055be394efcf823e6))
* **agents:** a question carries what the run already found ([#2594](https://github.com/theexperiencecompany/gaia/issues/2594)) ([c315321](https://github.com/theexperiencecompany/gaia/commit/c315321369acd5a9ee193c397ee1891ad534b4f0))
* **agents:** a refused finish offers only the outcomes finish_task accepts ([#2833](https://github.com/theexperiencecompany/gaia/issues/2833)) ([15ddb3d](https://github.com/theexperiencecompany/gaia/commit/15ddb3da0a885a1d5e76408b39bf88aeb633f1e2))
* **agents:** a tool call that answers with an error counts as failed ([#2881](https://github.com/theexperiencecompany/gaia/issues/2881)) ([37565f9](https://github.com/theexperiencecompany/gaia/commit/37565f94be629fd6ee8ab6f31958bdf5d6a9e4a4))
* **agents:** GAIA drafts the reply instead of asking what it should say ([#2684](https://github.com/theexperiencecompany/gaia/issues/2684)) ([9c07eca](https://github.com/theexperiencecompany/gaia/commit/9c07eca22a7f537c737cf6bd3ff79b962cc12927))
* **agents:** GAIA looks in your apps before it says it doesn't know ([#2780](https://github.com/theexperiencecompany/gaia/issues/2780)) ([c3ba950](https://github.com/theexperiencecompany/gaia/commit/c3ba950b58251a7747da77c60d0cb6cbeb3d7021))
* **agents:** GAIA's traces go through its own Langfuse client ([#2886](https://github.com/theexperiencecompany/gaia/issues/2886)) ([114b2f1](https://github.com/theexperiencecompany/gaia/commit/114b2f126039b2b80607266751a05fc2ea1dde13))
* **analytics:** the analytics e2e runs end to end again, and a workflow run keeps its browser session ([#3143](https://github.com/theexperiencecompany/gaia/issues/3143)) ([421058c](https://github.com/theexperiencecompany/gaia/commit/421058c954f73befc8dca7567e43d1516668ea2c))
* **api:** a deploy lets background work finish ([#2569](https://github.com/theexperiencecompany/gaia/issues/2569)) ([1e2f7f7](https://github.com/theexperiencecompany/gaia/commit/1e2f7f71757d1f5cf3077c4d18cfd3b9d77a5619))
* **api:** a dropped Redis connection no longer leaves devices deaf or settings old ([#2571](https://github.com/theexperiencecompany/gaia/issues/2571)) ([23ca320](https://github.com/theexperiencecompany/gaia/commit/23ca320b4e2c71d3df6659d7939314e036c81bc8))
* **api:** a slow trace server no longer fills the backend with conversations ([#2935](https://github.com/theexperiencecompany/gaia/issues/2935)) ([2d3ec55](https://github.com/theexperiencecompany/gaia/commit/2d3ec55ce122906be433fa9c8d1d02052f311101))
* **api:** an account still loads when a newer build stored its email choices ([#2800](https://github.com/theexperiencecompany/gaia/issues/2800)) ([c868edc](https://github.com/theexperiencecompany/gaia/commit/c868edcac084c3d6c8af21e052c7332df618e748))
* **api:** calendar edits keep guests and links, and mail text is found and kept ([#2500](https://github.com/theexperiencecompany/gaia/issues/2500)) ([b90d791](https://github.com/theexperiencecompany/gaia/commit/b90d7919b62a4b4519ec60d82222c4315402a265))
* **api:** find Linear issues by filter instead of filtering the first hits ([#2761](https://github.com/theexperiencecompany/gaia/issues/2761)) ([25eab0d](https://github.com/theexperiencecompany/gaia/commit/25eab0d61e7ea36f585f72f04f840c576bd97069))
* **api:** finished work whose result could not be saved is no longer reported lost to a server crash ([#1947](https://github.com/theexperiencecompany/gaia/issues/1947)) ([3e26ba7](https://github.com/theexperiencecompany/gaia/commit/3e26ba715e94449acdb2425ae78cfcba0d64c814))
* **api:** generated types survive a union whose members are told apart by a field ([#2791](https://github.com/theexperiencecompany/gaia/issues/2791)) ([799ae41](https://github.com/theexperiencecompany/gaia/commit/799ae410e3312cefa72456cb6d353cc9498be504))
* **api:** let read-only runs read with our app tools, and stop odd headers blanking an email ([#2603](https://github.com/theexperiencecompany/gaia/issues/2603)) ([46b6a69](https://github.com/theexperiencecompany/gaia/commit/46b6a69468b277fa0845affa96a0e97726324193))
* **api:** links, onboarding, passwords and account deletion keep what they should ([#2539](https://github.com/theexperiencecompany/gaia/issues/2539)) ([fcdb868](https://github.com/theexperiencecompany/gaia/commit/fcdb86824e832bd5ca6cc5d7c3616024e8c04169))
* **api:** long unbroken text no longer stalls the address and JSON readers ([#2635](https://github.com/theexperiencecompany/gaia/issues/2635)) ([510a7fe](https://github.com/theexperiencecompany/gaia/commit/510a7fe7817b234d6267d917097b2edb51a6701c))
* **api:** move voice mode off the ElevenLabs voices retiring on December 31 ([#2760](https://github.com/theexperiencecompany/gaia/issues/2760)) ([480645b](https://github.com/theexperiencecompany/gaia/commit/480645be3bc0bd1421f181e2d2147a6264db265d))
* **api:** older holo cards show their phrase instead of raw model output ([#2764](https://github.com/theexperiencecompany/gaia/issues/2764)) ([bbb514c](https://github.com/theexperiencecompany/gaia/commit/bbb514caa4f94d50f674cd4624c270b57bd11a19))
* **api:** one failed Redis call no longer ends a lock early ([#2567](https://github.com/theexperiencecompany/gaia/issues/2567)) ([911d55d](https://github.com/theexperiencecompany/gaia/commit/911d55d68c7fa227d3552a90d3df1c8405b6143b))
* **api:** one-time sign-in and pairing codes work once, and webhooks need a secret ([#2486](https://github.com/theexperiencecompany/gaia/issues/2486)) ([e6e1646](https://github.com/theexperiencecompany/gaia/commit/e6e164638451c268dea0327e0a306e191d213d80))
* **api:** public pages, logs and Discord cards show only what they need to ([#3027](https://github.com/theexperiencecompany/gaia/issues/3027)) ([c44c409](https://github.com/theexperiencecompany/gaia/commit/c44c409b51e4ada79562b65833b1029bdf795f26))
* **api:** refuse unchecked sessions, cap app registrations and send security headers ([#3002](https://github.com/theexperiencecompany/gaia/issues/3002)) ([e331aae](https://github.com/theexperiencecompany/gaia/commit/e331aae32dc38eb492d3c5bb4f11977547c0069e))
* **api:** trigger events, webhooks and payments are checked before they count ([#2955](https://github.com/theexperiencecompany/gaia/issues/2955)) ([0b53348](https://github.com/theexperiencecompany/gaia/commit/0b53348b48c9b21e97f298b390b97dd9aab2e64d))
* **api:** Workers AI passes the setup wizard's provider test ([#2021](https://github.com/theexperiencecompany/gaia/issues/2021)) ([3d6f565](https://github.com/theexperiencecompany/gaia/commit/3d6f565a6a6d0acd8cac3f24addbef1207a3ff59))
* **api:** workflows keep their triggers and emails, and reminders stop only when asked ([#2495](https://github.com/theexperiencecompany/gaia/issues/2495)) ([9a98f14](https://github.com/theexperiencecompany/gaia/commit/9a98f14cc9ab92f5351a4d3b21e86eedd8d38ada))
* **approvals:** a yes to what GAIA just asked is never questioned about an older item ([#2885](https://github.com/theexperiencecompany/gaia/issues/2885)) ([ca48e29](https://github.com/theexperiencecompany/gaia/commit/ca48e297bb4a41cd04d83fef3d512297b7412f27))
* **approvals:** send means send, GAIA takes your word, and an email shows once ([#3050](https://github.com/theexperiencecompany/gaia/issues/3050)) ([e53290c](https://github.com/theexperiencecompany/gaia/commit/e53290c96b14468ddd314146ae0e21e4fdbb1d8c))
* **asks:** an answer given in a newer chat resumes the work of the chat that asked ([#2423](https://github.com/theexperiencecompany/gaia/issues/2423)) ([2ce0de6](https://github.com/theexperiencecompany/gaia/commit/2ce0de6870727894cb1047722f39d82ba1852dcc))
* **asks:** an answer given in a newer chat resumes the work of the chat that asked ([#2423](https://github.com/theexperiencecompany/gaia/issues/2423)) ([2ce0de6](https://github.com/theexperiencecompany/gaia/commit/2ce0de6870727894cb1047722f39d82ba1852dcc))
* **auth:** check who finishes a connection, link or first signup ([#3030](https://github.com/theexperiencecompany/gaia/issues/3030)) ([26b54f1](https://github.com/theexperiencecompany/gaia/commit/26b54f1d970119de4ad1f3c9648a6eec31b27e7f))
* **auth:** sign-ins, pairing links and shared keys act only for their owner ([#2956](https://github.com/theexperiencecompany/gaia/issues/2956)) ([799aa28](https://github.com/theexperiencecompany/gaia/commit/799aa2803591b35cbb0c0c2f206cb1feb48cf8e9))
* **billing:** GAIA stops saying there is a free plan ([#2598](https://github.com/theexperiencecompany/gaia/issues/2598)) ([bea2b0e](https://github.com/theexperiencecompany/gaia/commit/bea2b0e96407c6fbfaf3becfbfc1b503299f8a6a))
* **bots:** a browser run shows one photo that updates, not one per page ([#2744](https://github.com/theexperiencecompany/gaia/issues/2744)) ([5d64177](https://github.com/theexperiencecompany/gaia/commit/5d64177d5e0ff2ffffcb4fe37f15d26de61aba85))
* **bots:** a reply no queue accepts is sent again, not counted as sent ([#2572](https://github.com/theexperiencecompany/gaia/issues/2572)) ([c2ba48a](https://github.com/theexperiencecompany/gaia/commit/c2ba48a62807b85e4bac042af5978348c15f3be3))
* **bots:** a very long blank run no longer freezes the bot ([#2681](https://github.com/theexperiencecompany/gaia/issues/2681)) ([fe930c3](https://github.com/theexperiencecompany/gaia/commit/fe930c3a758959b45d68ccef733abe0c8f8fa6b2))
* **bots:** the bots' stream is no longer cut off every five minutes ([#3092](https://github.com/theexperiencecompany/gaia/issues/3092)) ([0d6832d](https://github.com/theexperiencecompany/gaia/commit/0d6832d3319d27f9b954a637c3307ad5d72d0205))
* **briefings:** opening an app's connection no longer relearns its scout ([#2731](https://github.com/theexperiencecompany/gaia/issues/2731)) ([387ef53](https://github.com/theexperiencecompany/gaia/commit/387ef53c6de8e9154551e905e0f9188fd7213a85))
* **briefing:** the picture of a brief opens after its preview was seen ([#3120](https://github.com/theexperiencecompany/gaia/issues/3120)) ([b876cad](https://github.com/theexperiencecompany/gaia/commit/b876cadd48e9cc74fb217122cca8f2581836621a))
* **browser:** a button the gate cannot read is never pressed without asking ([#2968](https://github.com/theexperiencecompany/gaia/issues/2968)) ([95c9041](https://github.com/theexperiencecompany/gaia/commit/95c9041b0223eed99b2c4e64a8cfa04b25e8f78c))
* **browser:** a call to the browser host no longer fails on a connection it is closing ([#2988](https://github.com/theexperiencecompany/gaia/issues/2988)) ([0232b58](https://github.com/theexperiencecompany/gaia/commit/0232b58ab6d3787b31d07c606c9945e9457c8d4f))
* **browser:** a downloaded file lands in the chat even as its first file ([cf41b51](https://github.com/theexperiencecompany/gaia/commit/cf41b5109c52d79452b85dcba19fc8491ef36132))
* **browser:** a downloaded file reaches the chat even as its first file ([#2938](https://github.com/theexperiencecompany/gaia/issues/2938)) ([cf41b51](https://github.com/theexperiencecompany/gaia/commit/cf41b5109c52d79452b85dcba19fc8491ef36132))
* **browser:** a long browser task keeps its form at the time limit, now 45 minutes ([#3152](https://github.com/theexperiencecompany/gaia/issues/3152)) ([b933c2c](https://github.com/theexperiencecompany/gaia/commit/b933c2c43423ab8d662fbcdabbc2ad7c19186710))
* **browser:** a page that draws itself late is no longer read as empty ([#2949](https://github.com/theexperiencecompany/gaia/issues/2949)) ([bca6a2c](https://github.com/theexperiencecompany/gaia/commit/bca6a2cd7d3bfc6d2c6b067fab00ec7dc285e883))
* **browser:** a password typed again no longer doubles up in the field ([#2714](https://github.com/theexperiencecompany/gaia/issues/2714)) ([3b34d5b](https://github.com/theexperiencecompany/gaia/commit/3b34d5bcf3a8bc7245aa1caad01b0abf2368e2d5))
* **browser:** a site that wraps its own page functions is listed again, not waited out ([cb2f214](https://github.com/theexperiencecompany/gaia/commit/cb2f2146631b05bbd535cd5a7eb4530c948aafb4))
* **browser:** a web form asks you once, at its final step ([#2719](https://github.com/theexperiencecompany/gaia/issues/2719)) ([6c7d804](https://github.com/theexperiencecompany/gaia/commit/6c7d80479e0ec1acf90ca1395036bcc00c0ace11))
* **browser:** approvals no longer miss a final button on a scrolled page or in another language ([#2911](https://github.com/theexperiencecompany/gaia/issues/2911)) ([7cdbf84](https://github.com/theexperiencecompany/gaia/commit/7cdbf84ba89bf4fccf3a27ec1f6d8fc3492d1baa))
* **browser:** approvals skip search boxes and to-do lists, and cover adding money or a card ([#2950](https://github.com/theexperiencecompany/gaia/issues/2950)) ([77caaef](https://github.com/theexperiencecompany/gaia/commit/77caaeffce36cce7de3228606c3420389eead002))
* **browser:** Continue with Google opens every time, and typing reaches the live page ([#3122](https://github.com/theexperiencecompany/gaia/issues/3122)) ([2669237](https://github.com/theexperiencecompany/gaia/commit/266923760cbe1f3a71c10ef2d3136115109c5e31))
* **browser:** opening a "New request" form no longer waits for an approval ([#2709](https://github.com/theexperiencecompany/gaia/issues/2709)) ([dac54c1](https://github.com/theexperiencecompany/gaia/commit/dac54c1ff0bcd51f67e0383b793ce293c8a6e797))
* **browser:** pages that wrap their own functions are listed again, without a 7 second wait ([#3151](https://github.com/theexperiencecompany/gaia/issues/3151)) ([cb2f214](https://github.com/theexperiencecompany/gaia/commit/cb2f2146631b05bbd535cd5a7eb4530c948aafb4))
* **browser:** picking a date no longer asks for approval, and a waiting step is not called done ([#2919](https://github.com/theexperiencecompany/gaia/issues/2919)) ([d548d8d](https://github.com/theexperiencecompany/gaia/commit/d548d8d16b4311f019776386b13ef4593e3a7297))
* **browser:** the live page feels like a phone page, and an expired link can be reopened ([#2717](https://github.com/theexperiencecompany/gaia/issues/2717)) ([baa2561](https://github.com/theexperiencecompany/gaia/commit/baa2561b24749b2ad31ec2311832f7eb2e16ca53))
* **browser:** the live view tests no longer fail at random ([#2933](https://github.com/theexperiencecompany/gaia/issues/2933)) ([12b2406](https://github.com/theexperiencecompany/gaia/commit/12b24068c112ed6a6c4624116c28f389ccb4a408))
* **browser:** vague buttons that book or send now ask, and a site that blocks GAIA is said plainly ([#3007](https://github.com/theexperiencecompany/gaia/issues/3007)) ([3dac683](https://github.com/theexperiencecompany/gaia/commit/3dac683af54a27e93274b9801bb0bbdd54d45dd8))
* **calendar:** one read tells the whole event, and a change leaves the rest alone ([#2756](https://github.com/theexperiencecompany/gaia/issues/2756)) ([fd5ba65](https://github.com/theexperiencecompany/gaia/commit/fd5ba65a0d0afd35dc2945ab966ce255295f275d))
* **chat:** a new message or a Stop never waits for the last reply's suggestion chips ([#2786](https://github.com/theexperiencecompany/gaia/issues/2786)) ([e2abbb4](https://github.com/theexperiencecompany/gaia/commit/e2abbb453d2d889f388bdb4a8cdd451582ca2eb9))
* **chat:** delete a chat's agent state by its exact names ([#3013](https://github.com/theexperiencecompany/gaia/issues/3013)) ([a3d2132](https://github.com/theexperiencecompany/gaia/commit/a3d21328a02cb35a07d9002ad9e973edf5c19ba6))
* **checkpoints:** strip superseded channel state from ancestor checkpoints nightly ([#2178](https://github.com/theexperiencecompany/gaia/issues/2178)) ([397a5d6](https://github.com/theexperiencecompany/gaia/commit/397a5d6446174416ff1cc5b624c0ab9ed85bfc5d))
* **ci:** mutation testing checks the expression in a SQLAlchemy cast ([#2535](https://github.com/theexperiencecompany/gaia/issues/2535)) ([f1d31d8](https://github.com/theexperiencecompany/gaia/commit/f1d31d8786f9157a5a927874217e90acff5f6171))
* **ci:** parallel local mutation lanes stop sharing test databases ([#2516](https://github.com/theexperiencecompany/gaia/issues/2516)) ([c88cd41](https://github.com/theexperiencecompany/gaia/commit/c88cd418fb3de6a81af8f9cecdb46a2b0bb98e00))
* **ci:** parallel local mutation lanes stop sharing test databases, and a manual run can take a base ([c88cd41](https://github.com/theexperiencecompany/gaia/commit/c88cd418fb3de6a81af8f9cecdb46a2b0bb98e00))
* **connected-apps:** an app that asks GAIA gets all of the answer, not only its last message ([#2787](https://github.com/theexperiencecompany/gaia/issues/2787)) ([3cad28d](https://github.com/theexperiencecompany/gaia/commit/3cad28d17a96638478ee2eec67b304b12773a6c9))
* **conversation:** a finished result is never ended without a word ([#2841](https://github.com/theexperiencecompany/gaia/issues/2841)) ([9a5dcfa](https://github.com/theexperiencecompany/gaia/commit/9a5dcfa7eeb42344aa80c27a48f29bc6767afbb2))
* **db:** a query cancelled twice no longer breaks the next one ([#2768](https://github.com/theexperiencecompany/gaia/issues/2768)) ([aecf456](https://github.com/theexperiencecompany/gaia/commit/aecf456025e0e700d89dc4a739be122cec6d236c))
* **db:** a read of a user's data must say whose it is ([#2792](https://github.com/theexperiencecompany/gaia/issues/2792)) ([6c03881](https://github.com/theexperiencecompany/gaia/commit/6c03881a4ef1604798d789e6b2f14d4cc0559d2b))
* **db:** a rolled-back release boots on the schema the newer one migrated ([#2573](https://github.com/theexperiencecompany/gaia/issues/2573)) ([2c5ffc0](https://github.com/theexperiencecompany/gaia/commit/2c5ffc00b641e6ae1ac43a454bb2028ba4898ae6))
* **db:** a transaction that lost a statement never reports success ([#2568](https://github.com/theexperiencecompany/gaia/issues/2568)) ([0ffaaa9](https://github.com/theexperiencecompany/gaia/commit/0ffaaa96b93e0cbbc11a58d682a6ff6246ea6723))
* **db:** the older of two saves no longer stays in the cache ([#2570](https://github.com/theexperiencecompany/gaia/issues/2570)) ([9002442](https://github.com/theexperiencecompany/gaia/commit/900244203f189c46530ff4fab18da2c555305069))
* deleting a chat deletes its files too ([#3056](https://github.com/theexperiencecompany/gaia/issues/3056)) ([2b083ec](https://github.com/theexperiencecompany/gaia/commit/2b083ec367683dfc42e6729843a230efd2a457e6))
* **deploy:** a deploy no longer cuts off chats and background work ([#2971](https://github.com/theexperiencecompany/gaia/issues/2971)) ([2562a85](https://github.com/theexperiencecompany/gaia/commit/2562a852cdf0af9bbc2997b9be7597daa017be32))
* **deploy:** a deploy that leaves the browser alone no longer closes the ones in use ([#2973](https://github.com/theexperiencecompany/gaia/issues/2973)) ([f88e3a0](https://github.com/theexperiencecompany/gaia/commit/f88e3a0c0cf6541cf52f2a5d7e35041bbc67eff7))
* **deps:** bump pypdf and wcmatch past two security advisories ([#2525](https://github.com/theexperiencecompany/gaia/issues/2525)) ([91aecda](https://github.com/theexperiencecompany/gaia/commit/91aecdaf25b5622424441b8de709a4824ff87442))
* **desktop:** a GitHub rate limit no longer toasts "Server error" on page loads ([#2022](https://github.com/theexperiencecompany/gaia/issues/2022)) ([90fcdf0](https://github.com/theexperiencecompany/gaia/commit/90fcdf0bbed90df40e02d8f148c170566e515f46))
* **desktop:** sign-in, updates, pairing and server addresses hold ([#2541](https://github.com/theexperiencecompany/gaia/issues/2541)) ([7876ad0](https://github.com/theexperiencecompany/gaia/commit/7876ad098be4d657571be991f74b6562791bd09a))
* **dev:** a direct executor run can call tools again, because it carries the stream id the approval gate requires ([#2006](https://github.com/theexperiencecompany/gaia/issues/2006)) ([a590cd7](https://github.com/theexperiencecompany/gaia/commit/a590cd78fff6d10f27d2df0151c9efdabce02886))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **executor:** a run that dies tells the user how far it got ([#3012](https://github.com/theexperiencecompany/gaia/issues/3012)) ([f6e1509](https://github.com/theexperiencecompany/gaia/commit/f6e1509c252002e4e038cdcdde91222325ae9ff3))
* **hil:** a decision that lands mid-run is read as that decision ([#2825](https://github.com/theexperiencecompany/gaia/issues/2825)) ([8977599](https://github.com/theexperiencecompany/gaia/commit/8977599da50e74abcb477d60318c237d3bd70d90))
* **hil:** a to-do's title counts as the user's words only when the user asked for it ([#2642](https://github.com/theexperiencecompany/gaia/issues/2642)) ([9b2d385](https://github.com/theexperiencecompany/gaia/commit/9b2d385bb3ba6957ffb9487ada6954683ffefa24))
* **hil:** a tool asks first under every name it has ([#2656](https://github.com/theexperiencecompany/gaia/issues/2656)) ([ea528f8](https://github.com/theexperiencecompany/gaia/commit/ea528f8edd768f20c37787c41ee02956723d1e10))
* **hil:** an unreadable preference store asks instead of refusing the call ([#3126](https://github.com/theexperiencecompany/gaia/issues/3126)) ([ade7cba](https://github.com/theexperiencecompany/gaia/commit/ade7cba27ae035f9414b0401a5f38e94fa081c29))
* **hil:** approvals name everyone an action reaches, and unlisted tools ask first ([#3034](https://github.com/theexperiencecompany/gaia/issues/3034)) ([02f6589](https://github.com/theexperiencecompany/gaia/commit/02f65893776ebb1d561301851d587fa7e3769fcc))
* **hil:** only a call the user can undo, with nobody else reached, runs as contained ([#2651](https://github.com/theexperiencecompany/gaia/issues/2651)) ([1373f87](https://github.com/theexperiencecompany/gaia/commit/1373f8797f827111361bd2684fa565751bd80ec3))
* **hil:** only what the user typed lets later work act without asking ([#2649](https://github.com/theexperiencecompany/gaia/issues/2649)) ([3666ec8](https://github.com/theexperiencecompany/gaia/commit/3666ec8a6f527e242a361853e75ec129ecfeeb3e))
* **hil:** the approval check judges the tool that will run ([#2734](https://github.com/theexperiencecompany/gaia/issues/2734)) ([66ac915](https://github.com/theexperiencecompany/gaia/commit/66ac915fb7f7f0d01a0beaa0b15e17ff87253c1c))
* iMessage numbers, long captions, IPv6 files and composer shortcuts ([#2542](https://github.com/theexperiencecompany/gaia/issues/2542)) ([d065db5](https://github.com/theexperiencecompany/gaia/commit/d065db5f3c0be4ae5f4a2c88bfb821d58535f2be))
* **integrations:** the tools an app opens with are ones it still has ([#2666](https://github.com/theexperiencecompany/gaia/issues/2666)) ([995a8d4](https://github.com/theexperiencecompany/gaia/commit/995a8d42e620f12f572591005d54e98bc8cfa275))
* **linkedin:** posts, comments and reactions reach LinkedIn again ([#3118](https://github.com/theexperiencecompany/gaia/issues/3118)) ([b331f9d](https://github.com/theexperiencecompany/gaia/commit/b331f9dc2356498a2b3d2580ce76e77ab72855b9))
* **llm:** a custom endpoint's tokens are counted once ([#2655](https://github.com/theexperiencecompany/gaia/issues/2655)) ([d6342ff](https://github.com/theexperiencecompany/gaia/commit/d6342ff95a221fc0564c5dcd1308bb3b7532ca09))
* **llm:** a model call that never answers no longer costs the whole job ([#2620](https://github.com/theexperiencecompany/gaia/issues/2620)) ([cae19dc](https://github.com/theexperiencecompany/gaia/commit/cae19dc15eea31ec6dca51f6369914599ec55ef7))
* **llm:** count a custom endpoint's usage once when it repeats it while streaming ([d6342ff](https://github.com/theexperiencecompany/gaia/commit/d6342ff95a221fc0564c5dcd1308bb3b7532ca09))
* **marketplace:** app pages stop overloading the API, and built-in apps stay in search ([#3016](https://github.com/theexperiencecompany/gaia/issues/3016)) ([0618ece](https://github.com/theexperiencecompany/gaia/commit/0618ece876b9d9c65982508d23e83eca56fb903c))
* **marketplace:** opening app pages no longer overloads the database ([#3028](https://github.com/theexperiencecompany/gaia/issues/3028)) ([d615336](https://github.com/theexperiencecompany/gaia/commit/d6153364ba4bdcc19abb33631d5671ae4de06fdc))
* **mcp:** a connected server can only act and sign in as itself ([#2945](https://github.com/theexperiencecompany/gaia/issues/2945)) ([d453265](https://github.com/theexperiencecompany/gaia/commit/d4532654be615ba1275401489d3ad022b7013ee4))
* **mcp:** the MCP library no longer reports to its makers ([aeb8d7c](https://github.com/theexperiencecompany/gaia/commit/aeb8d7cc32af827abe6081d8bb67c5f202a59bfd))
* **mcp:** turn off the MCP library's own usage reporting ([#3109](https://github.com/theexperiencecompany/gaia/issues/3109)) ([aeb8d7c](https://github.com/theexperiencecompany/gaia/commit/aeb8d7cc32af827abe6081d8bb67c5f202a59bfd))
* **memory:** imports run in the background and no longer fail on old memories ([#2983](https://github.com/theexperiencecompany/gaia/issues/2983)) ([7111614](https://github.com/theexperiencecompany/gaia/commit/711161481b14ac8b7da6f0829c215906a3c5787e))
* **memory:** keep every exchange, retry outages and stop duplicate facts ([#2502](https://github.com/theexperiencecompany/gaia/issues/2502)) ([9945199](https://github.com/theexperiencecompany/gaia/commit/994519938a903ae0bcab04cd015bfd2edad1ea1f))
* **memory:** save dated facts and memory documents again ([#2499](https://github.com/theexperiencecompany/gaia/issues/2499)) ([9d24444](https://github.com/theexperiencecompany/gaia/commit/9d244443d290f8a6202745027ac44392ea513595))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **mobile:** connecting Gmail and the calendar opens in the app and comes back to it ([#2575](https://github.com/theexperiencecompany/gaia/issues/2575)) ([754c4c0](https://github.com/theexperiencecompany/gaia/commit/754c4c09c4478da15f0722bcbb0a81aa0e047ebb))
* **mobile:** signing out or unlinking a phone ends its session and its pushes ([#2576](https://github.com/theexperiencecompany/gaia/issues/2576)) ([ba75d6c](https://github.com/theexperiencecompany/gaia/commit/ba75d6ccc70e48a738d11ed46552197968921332))
* **notion:** moving a page works ([#3121](https://github.com/theexperiencecompany/gaia/issues/3121)) ([4eb1595](https://github.com/theexperiencecompany/gaia/commit/4eb1595fa9d95731c3dda1a3fe3fa40d27c94bb6))
* **payments:** a lapse spares someone still paying, and a cancel taken back clears ([5e2bad8](https://github.com/theexperiencecompany/gaia/commit/5e2bad8ea984e922a8a748850dce8d2d4aefcfa8))
* **payments:** a newly paid Apple period starts clean, without the last one's failed payment ([#2697](https://github.com/theexperiencecompany/gaia/issues/2697)) ([693a59f](https://github.com/theexperiencecompany/gaia/commit/693a59fb7240ad094a54dcd8ac1f55be95247fe9))
* **payments:** a purchase from Xcode's test store needs its certificate ([#2632](https://github.com/theexperiencecompany/gaia/issues/2632)) ([5fc129f](https://github.com/theexperiencecompany/gaia/commit/5fc129ff6a7397af6591efe643c441ca98c68513))
* **payments:** an older billing report never overwrites a newer one ([#2580](https://github.com/theexperiencecompany/gaia/issues/2580)) ([35768e7](https://github.com/theexperiencecompany/gaia/commit/35768e7b3bdef523bd7f0e6003fd6ff9735afca4))
* **payments:** keep workflows running for someone still paying, and clear a cancellation taken back ([#2563](https://github.com/theexperiencecompany/gaia/issues/2563)) ([5e2bad8](https://github.com/theexperiencecompany/gaia/commit/5e2bad8ea984e922a8a748850dce8d2d4aefcfa8))
* **reminders:** GAIA can move a reminder, and a moved one fires at its new time ([#2890](https://github.com/theexperiencecompany/gaia/issues/2890)) ([63210c2](https://github.com/theexperiencecompany/gaia/commit/63210c27b9782fe6ab18c5e723b0abbcda3c2b50))
* **search:** GAIA says when web search is down, instead of finding nothing ([#2900](https://github.com/theexperiencecompany/gaia/issues/2900)) ([2d9635f](https://github.com/theexperiencecompany/gaia/commit/2d9635f6d315da188f2cf93e0412ab2f98a70407))
* **security:** close an internal-network hole, and clear what fails the SonarCloud gate ([#2628](https://github.com/theexperiencecompany/gaia/issues/2628)) ([5048dbe](https://github.com/theexperiencecompany/gaia/commit/5048dbe50f0d43ed4d99796a8920a39e5a472f26))
* **security:** replace orjson, whose holes have no fix, with a patched fork ([#2676](https://github.com/theexperiencecompany/gaia/issues/2676)) ([d8565cd](https://github.com/theexperiencecompany/gaia/commit/d8565cdb6ef93399a191e4142bc228938bdcfd42))
* **selfhost:** loading the local memory model no longer freezes the server ([3adc74c](https://github.com/theexperiencecompany/gaia/commit/3adc74cda387fff9e8d8661face39207c1b9891d))
* **selfhost:** the first message after a restart no longer freezes the server ([#2836](https://github.com/theexperiencecompany/gaia/issues/2836)) ([3adc74c](https://github.com/theexperiencecompany/gaia/commit/3adc74cda387fff9e8d8661face39207c1b9891d))
* **seo:** no dead page in the sitemap, and the thin app pages say more ([#3096](https://github.com/theexperiencecompany/gaia/issues/3096)) ([b952b1e](https://github.com/theexperiencecompany/gaia/commit/b952b1e98152607b458946e2359c2ec9e804166b))
* skills survive the cache, old memories expire again, and link previews load in batches ([#2728](https://github.com/theexperiencecompany/gaia/issues/2728)) ([8cc8e1a](https://github.com/theexperiencecompany/gaia/commit/8cc8e1abade889e3c6809d9b9a6e9073f9f0ba11))
* **storage:** workspace paths are opened in one place and stay inside the user's folder ([#3049](https://github.com/theexperiencecompany/gaia/issues/3049)) ([cb222a7](https://github.com/theexperiencecompany/gaia/commit/cb222a729797a068b45fe80dc97e5e785b69a69d))
* **tests:** remove the causes of eight tests that fail at random ([#2612](https://github.com/theexperiencecompany/gaia/issues/2612)) ([68b47e7](https://github.com/theexperiencecompany/gaia/commit/68b47e758bf1e70abb6e53088457e8fd1d0dc89a))
* **tests:** the storage tests no longer fail at random on the first possible date ([#2975](https://github.com/theexperiencecompany/gaia/issues/2975)) ([c49eb33](https://github.com/theexperiencecompany/gaia/commit/c49eb330aeaadf9134bc503e45830846fdc6df11))
* **tests:** three API tests no longer fail because the year changed ([#3154](https://github.com/theexperiencecompany/gaia/issues/3154)) ([21b47f0](https://github.com/theexperiencecompany/gaia/commit/21b47f0fcc63e27b2496340a29737a745336d685))
* **tests:** two servers in the browser test stack never share a port ([#2942](https://github.com/theexperiencecompany/gaia/issues/2942)) ([4328d81](https://github.com/theexperiencecompany/gaia/commit/4328d81603816bf388b8408ed193f03c56223f95))
* **todos:** a tracked todo's activity log records facts, and the app shows each by its label ([#2332](https://github.com/theexperiencecompany/gaia/issues/2332)) ([0a5f693](https://github.com/theexperiencecompany/gaia/commit/0a5f693d17d3fed0470f49773522cb8fc0be13ea))
* **todos:** a tracked todo's activity log records facts, and the app shows each by its label ([#2332](https://github.com/theexperiencecompany/gaia/issues/2332)) ([0a5f693](https://github.com/theexperiencecompany/gaia/commit/0a5f693d17d3fed0470f49773522cb8fc0be13ea))
* **todos:** subtasks GAIA adds, ticks or removes together are all kept ([#2668](https://github.com/theexperiencecompany/gaia/issues/2668)) ([f756377](https://github.com/theexperiencecompany/gaia/commit/f756377c1388c24efc480f783dcaee3827294e69))
* **triggers:** a burst of app events waits in its own queue, and an accepted event survives a restart ([#2741](https://github.com/theexperiencecompany/gaia/issues/2741)) ([1359352](https://github.com/theexperiencecompany/gaia/commit/1359352c7b61de8c81468c73a13de9466c2950c5))
* **web:** public pages work for someone signed in without a plan or with an ended session ([#2940](https://github.com/theexperiencecompany/gaia/issues/2940)) ([024e893](https://github.com/theexperiencecompany/gaia/commit/024e89353a253f277164654adae62b74477e9439))
* **workflows:** a deploy hands running agent work to the next server instead of killing it ([#2735](https://github.com/theexperiencecompany/gaia/issues/2735)) ([2dcd70f](https://github.com/theexperiencecompany/gaia/commit/2dcd70fd603820babbcfe8f3487124889fcee489))
* **workflows:** a run's record keeps a call's arguments the way its card shows them ([#2665](https://github.com/theexperiencecompany/gaia/issues/2665)) ([7ccdd27](https://github.com/theexperiencecompany/gaia/commit/7ccdd27d9d929d519651a950c836a2034b2b8441))


### Performance Improvements

* **agents:** a chat that wakes after half an hour sheds its old memory notes ([#2880](https://github.com/theexperiencecompany/gaia/issues/2880)) ([5e3d876](https://github.com/theexperiencecompany/gaia/commit/5e3d876756aadfae42bac079e9829148fd4355e6))
* **agents:** a person's runs share the text about them, and everyday work has a price tag ([#2882](https://github.com/theexperiencecompany/gaia/issues/2882)) ([faa9e38](https://github.com/theexperiencecompany/gaia/commit/faa9e38d8b5c70c703712bedaeca3f092e7e8f3b))
* **agents:** an agent run costs about half as much and takes fewer steps ([#2604](https://github.com/theexperiencecompany/gaia/issues/2604)) ([465b1ad](https://github.com/theexperiencecompany/gaia/commit/465b1ad3481dc00c3f1443a737f175b07e45f542))
* **agents:** an app's guide is paid for once, not by every run ([#2669](https://github.com/theexperiencecompany/gaia/issues/2669)) ([7905caf](https://github.com/theexperiencecompany/gaia/commit/7905caf850fc0dbdda434a1572de6d69ce38dba4))
* **agents:** an opened app says what each of its tools takes ([#2888](https://github.com/theexperiencecompany/gaia/issues/2888)) ([befb1f0](https://github.com/theexperiencecompany/gaia/commit/befb1f0303dd85be70057cd196871beaa1aeb0ba))
* **agents:** each text in a Langfuse trace is stored once ([#2884](https://github.com/theexperiencecompany/gaia/issues/2884)) ([608b8d6](https://github.com/theexperiencecompany/gaia/commit/608b8d641c78cbfc675b1c7ab8906e4c0416a50c))
* **agents:** GAIA learns nothing from its own reports, and suggests replies only where one can be tapped ([4ef7c5d](https://github.com/theexperiencecompany/gaia/commit/4ef7c5d0dc864a0239912a84e5cb313fe97bd6e9))
* **agents:** GAIA learns nothing from its own reports, and suggests replies only where they show ([#2883](https://github.com/theexperiencecompany/gaia/issues/2883)) ([4ef7c5d](https://github.com/theexperiencecompany/gaia/commit/4ef7c5d0dc864a0239912a84e5cb313fe97bd6e9))
* **agents:** long runs keep working while their history is summarized ([#2748](https://github.com/theexperiencecompany/gaia/issues/2748)) ([b5b66fa](https://github.com/theexperiencecompany/gaia/commit/b5b66fa8a99ef7cb234c4c166865870cff3eeeae))
* **agents:** the last action of a run ends it ([#2887](https://github.com/theexperiencecompany/gaia/issues/2887)) ([444034e](https://github.com/theexperiencecompany/gaia/commit/444034e1c93452a99c34dc9748b08fdd21364229))
* **api-tests:** database tests reuse connections unless they change a login setting ([5705e03](https://github.com/theexperiencecompany/gaia/commit/5705e039ced81852a7d0423c58cf4bbdb8be66ea))
* **api-tests:** database tests reuse connections, halving the suite's time ([#2487](https://github.com/theexperiencecompany/gaia/issues/2487)) ([5705e03](https://github.com/theexperiencecompany/gaia/commit/5705e039ced81852a7d0423c58cf4bbdb8be66ea))
* **api:** a new install opens before its tool search is prepared ([#2497](https://github.com/theexperiencecompany/gaia/issues/2497)) ([54e788a](https://github.com/theexperiencecompany/gaia/commit/54e788a21385031a4f4b27c15deea2ccd43962fb))
* **api:** an edit to shared code no longer reinstalls every package in the image ([#2650](https://github.com/theexperiencecompany/gaia/issues/2650)) ([bcae380](https://github.com/theexperiencecompany/gaia/commit/bcae38001da630b2c21d76976f5bd34dae8f4905))
* **api:** build an app tool only when it is used ([#2951](https://github.com/theexperiencecompany/gaia/issues/2951)) ([8c7f84b](https://github.com/theexperiencecompany/gaia/commit/8c7f84bf1d2205d49712611fff2e9b371b534412))
* **api:** connected tools take a twentieth of the memory and connect without a freeze ([#2936](https://github.com/theexperiencecompany/gaia/issues/2936)) ([01eb850](https://github.com/theexperiencecompany/gaia/commit/01eb8503b9774c144e10d73fa820aa1e444432f1))
* **api:** defer third-party patches, constants SDK imports and cold provider warmup off boot ([#3097](https://github.com/theexperiencecompany/gaia/issues/3097)) ([ee455f2](https://github.com/theexperiencecompany/gaia/commit/ee455f2c34bdd19b2c20c6371f5161fae5108e79))
* **api:** hold about 50 MB less after a working day ([8f8a383](https://github.com/theexperiencecompany/gaia/commit/8f8a383db495de8ae4623f0e98cbeee7794e5384))
* **api:** idle-exit model workers and trim freed glibc heap pages ([#3098](https://github.com/theexperiencecompany/gaia/issues/3098)) ([198b1c6](https://github.com/theexperiencecompany/gaia/commit/198b1c6bd148b23ca0b7970a7f070702d8cfb386))
* **api:** load a module when something first uses it ([#2982](https://github.com/theexperiencecompany/gaia/issues/2982)) ([6708b9d](https://github.com/theexperiencecompany/gaia/commit/6708b9d8d16faec28625cd3260c6ebeb0cd624bd))
* **api:** the backend ends a working day about 70 MB smaller ([#2941](https://github.com/theexperiencecompany/gaia/issues/2941)) ([8f8a383](https://github.com/theexperiencecompany/gaia/commit/8f8a383db495de8ae4623f0e98cbeee7794e5384))
* **api:** the backend holds a quarter less memory and stops stalling replies ([#2932](https://github.com/theexperiencecompany/gaia/issues/2932)) ([9b83827](https://github.com/theexperiencecompany/gaia/commit/9b838272e51d135286e7de5294b7de8f100fedf2))
* **api:** the image ships the app's bytecode, so a start does not translate it again ([#2491](https://github.com/theexperiencecompany/gaia/issues/2491)) ([a6fb3a1](https://github.com/theexperiencecompany/gaia/commit/a6fb3a1ccc168ee86d34863d1533e9f8b3975282))
* **api:** the local model embeds one text at a time, so none is padded to the longest ([#2494](https://github.com/theexperiencecompany/gaia/issues/2494)) ([ee793c5](https://github.com/theexperiencecompany/gaia/commit/ee793c557c9383d47da078137f8306a4497aade0))
* **api:** the ranking model runs beside the backend, not in it ([#2963](https://github.com/theexperiencecompany/gaia/issues/2963)) ([483ffac](https://github.com/theexperiencecompany/gaia/commit/483ffac0b7530a2d0c8c32ff7bfd6e9b3cb7f941))
* **chat:** the component guide teaches only what a chat reply can draw ([#2667](https://github.com/theexperiencecompany/gaia/issues/2667)) ([4bd2e78](https://github.com/theexperiencecompany/gaia/commit/4bd2e78b36a2dad80a97c5e6e91983d05428bace))
* **ci:** a merge reaches production sooner ([#2553](https://github.com/theexperiencecompany/gaia/issues/2553)) ([698af3e](https://github.com/theexperiencecompany/gaia/commit/698af3ee9223fa83fffa1df178c405cc032ed60b))
* **ci:** checks that share the test services run beside the other checks ([#2488](https://github.com/theexperiencecompany/gaia/issues/2488)) ([c96ef37](https://github.com/theexperiencecompany/gaia/commit/c96ef37652f9fb56763677a05b4973964476a8ac))
* **ci:** cut PR, merge-queue and deploy wall time and ratchet speed budgets ([#2917](https://github.com/theexperiencecompany/gaia/issues/2917)) ([b9bd86d](https://github.com/theexperiencecompany/gaia/commit/b9bd86df15662ae37b1fdf283487b210b1038fe1))
* **ci:** mutation testing skips the type name inside a cast ([#2526](https://github.com/theexperiencecompany/gaia/issues/2526)) ([beabd5f](https://github.com/theexperiencecompany/gaia/commit/beabd5f19283f34362e574494244b38bb527d2e0))
* **ci:** parallelize E2E, Postgres contract, bot, mutation, and pipeline verification lanes ([#2969](https://github.com/theexperiencecompany/gaia/issues/2969)) ([0ebee5e](https://github.com/theexperiencecompany/gaia/commit/0ebee5ec253b29021879396c4caeeb3edd86eb09))
* **ci:** parallelize typed-boundaries/dead-code/ignore-staleness, reuse single DB migration, and fix web-screens API build ([#2964](https://github.com/theexperiencecompany/gaia/issues/2964)) ([6193ce6](https://github.com/theexperiencecompany/gaia/commit/6193ce6396b5ba9377501589b52f24463747ad55))
* **ci:** prebuilt postgres:ci, omit reused jobs, shard web-screens, balance web-e2e-screen, and fix CI flakes ([#2921](https://github.com/theexperiencecompany/gaia/issues/2921)) ([279fb11](https://github.com/theexperiencecompany/gaia/commit/279fb117e0ef365e9c96146227f314009e00a2a2))
* **ci:** the backend tests load the app once per machine, not five times ([#2583](https://github.com/theexperiencecompany/gaia/issues/2583)) ([1f05d85](https://github.com/theexperiencecompany/gaia/commit/1f05d8562b8a45fabd887b72e31f960892c41533))
* **ci:** the merge queue checks a change in about 6 minutes, not 9 ([#2566](https://github.com/theexperiencecompany/gaia/issues/2566)) ([d54fa12](https://github.com/theexperiencecompany/gaia/commit/d54fa1228c01da1152b0ba052579f9ee5522556b))
* **ci:** the slowest queue tests are split and stop waiting on the clock ([#2554](https://github.com/theexperiencecompany/gaia/issues/2554)) ([72fc7cf](https://github.com/theexperiencecompany/gaia/commit/72fc7cfad9309e006554c8e1a9a518c17114bc50))
* **ci:** the test workers load their libraries before coverage starts tracing ([#2490](https://github.com/theexperiencecompany/gaia/issues/2490)) ([e89df0b](https://github.com/theexperiencecompany/gaia/commit/e89df0bce35dafc66fcd2b673790dd766f379f1c))
* **db:** background jobs stop re-reading and rewriting data that has not changed ([#2939](https://github.com/theexperiencecompany/gaia/issues/2939)) ([393bc9a](https://github.com/theexperiencecompany/gaia/commit/393bc9ac320e5acd35e370f99507b4f06391877d))
* **db:** check a pooled connection only when it has sat idle ([#2515](https://github.com/theexperiencecompany/gaia/issues/2515)) ([680e293](https://github.com/theexperiencecompany/gaia/commit/680e293edf46c555421e6fae0abc6db951514325))
* **dev:** a commit checks only the files it touches ([#2611](https://github.com/theexperiencecompany/gaia/issues/2611)) ([84503c4](https://github.com/theexperiencecompany/gaia/commit/84503c48549883e75d8d34b33c397c3900c2f6ec))
* **dev:** a push tests its mutations first, in under half the time ([#3009](https://github.com/theexperiencecompany/gaia/issues/3009)) ([3a824ca](https://github.com/theexperiencecompany/gaia/commit/3a824cae8d9c042736df6087cf42fa00cb9178ea))
* **dev:** biome scans in a third of the memory, and a commit type-checks only what it reaches ([#2746](https://github.com/theexperiencecompany/gaia/issues/2746)) ([db031d9](https://github.com/theexperiencecompany/gaia/commit/db031d9664b923f8fbdb7cb1ec26d827936c89c8))
* **dev:** commits and pushes stop repeating work CI already does ([#2979](https://github.com/theexperiencecompany/gaia/issues/2979)) ([15355fa](https://github.com/theexperiencecompany/gaia/commit/15355fa149f8f83cee8656e3f7183d61f446fec0))
* **dev:** linting and commits take a third of the CPU ([#3017](https://github.com/theexperiencecompany/gaia/issues/3017)) ([4db630d](https://github.com/theexperiencecompany/gaia/commit/4db630d917e81b287c971c9c0d2a2d74747b3d81))
* **memory:** memory search reads far less, and saving a memory is faster ([#2943](https://github.com/theexperiencecompany/gaia/issues/2943)) ([a2ba2e9](https://github.com/theexperiencecompany/gaia/commit/a2ba2e99f5180f7d93030d9b77715363c61bd5f8))
* **selfhost:** gaia up and its test finish sooner ([#2551](https://github.com/theexperiencecompany/gaia/issues/2551)) ([07c54f0](https://github.com/theexperiencecompany/gaia/commit/07c54f09ca58badc886597d653cc9281ae468125))
* **selfhost:** the first code run no longer waits, and a source build makes each image once ([#2593](https://github.com/theexperiencecompany/gaia/issues/2593)) ([8d0afd6](https://github.com/theexperiencecompany/gaia/commit/8d0afd6ced094d2eb885618ce1368e5743777c03))
* the backend holds about 85 MB less memory on Pydantic 2.14 ([#2965](https://github.com/theexperiencecompany/gaia/issues/2965)) ([93dc238](https://github.com/theexperiencecompany/gaia/commit/93dc2382351a6a32646beef7ba6bbd45fd2e5810))
* **web:** optimize navigation, interactions, bundles, and local dev RAM/CPU ([#3105](https://github.com/theexperiencecompany/gaia/issues/3105)) ([29d7a68](https://github.com/theexperiencecompany/gaia/commit/29d7a68e08a1f94ee8e57c24464331c6dfa6a384))


### Documentation

* before a push, run your tests and git push ([#3042](https://github.com/theexperiencecompany/gaia/issues/3042)) ([a0dc258](https://github.com/theexperiencecompany/gaia/commit/a0dc258907e8b876edaf6bcc1b9668829ad02357))

## [0.28.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.27.0...api-v0.28.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* **browser:** drive the browser with browser-use 1.0 from the user's sandbox ([#2183](https://github.com/theexperiencecompany/gaia/issues/2183))

### Features

* **browser:** drive the browser with browser-use 1.0 from the user's sandbox ([#2183](https://github.com/theexperiencecompany/gaia/issues/2183)) ([0d689c4](https://github.com/theexperiencecompany/gaia/commit/0d689c4ca4c4b8224270570e44e0dcce41ad1a0e))
* **desktop:** load heygaia.io instead of a bundled web app; working restart-to-update ([#2184](https://github.com/theexperiencecompany/gaia/issues/2184)) ([8dc6b7c](https://github.com/theexperiencecompany/gaia/commit/8dc6b7ccc14934bba3d55b812cb7d41ac18f259c))


### Bug Fixes

* **browser:** refuse to boot when the retired BROWSER_FALLBACK_HOST_URL is set ([#2170](https://github.com/theexperiencecompany/gaia/issues/2170)) ([57ae8f1](https://github.com/theexperiencecompany/gaia/commit/57ae8f16d9591f86cc4543e2708b25114508b353))

## [0.27.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.26.0...api-v0.27.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* CHROMADB_HOST, CHROMADB_PORT and GAIA_CHROMA_COLLECTION_SUFFIX are gone and the chromadb compose service is removed. A self-host install that has not run CLI 0.8.0 must update through CLI 0.8.0 first: that release copies conversation chunks out of ChromaDB, and this one refuses to start until it has. Keep the gaia-selfhost_chroma_data volume until then; after that it is orphaned and can be deleted.

### Features

* **browser:** the executor drives the browser itself; delete the Browser-Use job path ([#2088](https://github.com/theexperiencecompany/gaia/issues/2088)) ([08d7297](https://github.com/theexperiencecompany/gaia/commit/08d72977cf639a2f8678340bbd45de6ed2bf0a96))
* remove ChromaDB ([b5e92d3](https://github.com/theexperiencecompany/gaia/commit/b5e92d357734ef6522bd7750fc77089878d6f1e2))


### Bug Fixes

* **agents:** a question goes out once; a bare yes is not an answer to which-one ([#2145](https://github.com/theexperiencecompany/gaia/issues/2145)) ([ffddfc7](https://github.com/theexperiencecompany/gaia/commit/ffddfc72802c9ad5f52383a092ad02a1b786a39e))
* **api:** refuse to boot without the browser takeover secret; approval card names the real reason ([#2136](https://github.com/theexperiencecompany/gaia/issues/2136)) ([403ba3b](https://github.com/theexperiencecompany/gaia/commit/403ba3b421e0707c7bbcd561227b5dd8f2e1c117))
* **browser:** close pre-log browser_task approvals on the ledger in the drain ([#2162](https://github.com/theexperiencecompany/gaia/issues/2162)) ([5905ac1](https://github.com/theexperiencecompany/gaia/commit/5905ac1e6a258cedfbb722a988f92226d84759d6))
* **deploy:** the browser job drain reads approvals through the ledger repository, with a real-services test ([#2163](https://github.com/theexperiencecompany/gaia/issues/2163)) ([e12b3cc](https://github.com/theexperiencecompany/gaia/commit/e12b3cc78f3c726fac4bd1b1cda00bf533ce998e))
* **memory:** bound the reranker's memory to its batch and input cap ([#2159](https://github.com/theexperiencecompany/gaia/issues/2159)) ([d514e8a](https://github.com/theexperiencecompany/gaia/commit/d514e8a5ed2d9efb2b2980883f0e605b5498012b))
* **memory:** cut hosted embedding inputs to OpenAI's token limits ([#2149](https://github.com/theexperiencecompany/gaia/issues/2149)) ([1a27762](https://github.com/theexperiencecompany/gaia/commit/1a2776221cfe039562bdc024432ac01424396aec))
* **observability:** send Langfuse spans in batches of 32 ([#2160](https://github.com/theexperiencecompany/gaia/issues/2160)) ([e9e5231](https://github.com/theexperiencecompany/gaia/commit/e9e523148f670778b2230ef3583432843867509c))
* **onboarding:** the day-zero hello waits up to 10 minutes for the user's first task to finish ([3627a6c](https://github.com/theexperiencecompany/gaia/commit/3627a6cdbd26d603199341e6b94b2f89e6fe2941))
* **tests:** a service test's Mongo rows and a browser stack's claim die with it ([#2166](https://github.com/theexperiencecompany/gaia/issues/2166)) ([8801fa9](https://github.com/theexperiencecompany/gaia/commit/8801fa965d20c58dd16ae3421dbb7615c7cced0c))

## [0.26.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.25.0...api-v0.26.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119))

### Features

* **agents:** a run that needs the user asks once and waits; the answer continues it ([#2134](https://github.com/theexperiencecompany/gaia/issues/2134)) ([1b623bf](https://github.com/theexperiencecompany/gaia/commit/1b623bf919a3ee838e3d27d0d6ea9b9ff54f048f))
* **agents:** one invocation layer records every tool call a run makes ([#1618](https://github.com/theexperiencecompany/gaia/issues/1618)) ([65ce329](https://github.com/theexperiencecompany/gaia/commit/65ce329de5de797ec64141f5f7be465b75dd7838))
* **agents:** outcome-ownership POC (ambiguity ladder, verified outcomes, tracked-todo ownership) ([#1562](https://github.com/theexperiencecompany/gaia/issues/1562)) ([0967be8](https://github.com/theexperiencecompany/gaia/commit/0967be84ce3e064ee9cdb49523245b4de0b1c1c0))
* **agents:** runs continue past their step cap while making progress; summarization always on ([#2095](https://github.com/theexperiencecompany/gaia/issues/2095)) ([cc08fad](https://github.com/theexperiencecompany/gaia/commit/cc08fad33412e8d1f5bf2ba35e995129de38d060))
* **analytics:** workflow:created carries its origin; activation counts only asked-for workflows ([#1603](https://github.com/theexperiencecompany/gaia/issues/1603)) ([507412c](https://github.com/theexperiencecompany/gaia/commit/507412c3983cab065e2fae9416a4b5dd06f18141))
* **api:** a restarted bot resumes the events stream after what it delivered, and voice reads wire 2 ([#1958](https://github.com/theexperiencecompany/gaia/issues/1958)) ([b83dd4b](https://github.com/theexperiencecompany/gaia/commit/b83dd4bb7659762766ab433af0f6eb5db6883947))
* **api:** a stream's request event carries its real bytes, and the bots log their git commit ([#1946](https://github.com/theexperiencecompany/gaia/issues/1946)) ([2bc8074](https://github.com/theexperiencecompany/gaia/commit/2bc807406db36877aaaff59d65cc69d6b13caab6))
* **api:** add any Composio app from chat, per user, behind three intent tools ([#2033](https://github.com/theexperiencecompany/gaia/issues/2033)) ([2005035](https://github.com/theexperiencecompany/gaia/commit/2005035210b5127a1f9e344c487c25d224f5e866))
* **api:** auto mode asks only when in doubt, and approval rules from chat stay behind approval ([#1876](https://github.com/theexperiencecompany/gaia/issues/1876)) ([93ac31d](https://github.com/theexperiencecompany/gaia/commit/93ac31d22d55354931d41d17a6e894e954fc9010))
* **api:** give tracked-todo trigger subscriptions a lifetime: max_fires and expires_at ([#2066](https://github.com/theexperiencecompany/gaia/issues/2066)) ([4511b6c](https://github.com/theexperiencecompany/gaia/commit/4511b6c7052e4e848f31c2f481057a744f62e6e4))
* **api:** inbox desk briefs once a day and says what needs you ([#1668](https://github.com/theexperiencecompany/gaia/issues/1668)) ([4abf4d0](https://github.com/theexperiencecompany/gaia/commit/4abf4d0224d54c51df1de7ddf67cb375b0697d89))
* **api:** inbox desk briefs once a day from per-account mail subagents ([4abf4d0](https://github.com/theexperiencecompany/gaia/commit/4abf4d0224d54c51df1de7ddf67cb375b0697d89))
* **api:** resume a chat, todo or workflow once the user connects or configures what it asked for ([#1779](https://github.com/theexperiencecompany/gaia/issues/1779)) ([e99a935](https://github.com/theexperiencecompany/gaia/commit/e99a935b339fd666c409883d9093ac413b6fd8d2))
* **api:** run every LLM role on Cloudflare Workers AI when it is configured ([#1771](https://github.com/theexperiencecompany/gaia/issues/1771)) ([c4990f0](https://github.com/theexperiencecompany/gaia/commit/c4990f077e527a1349dcd32275ae55ab144dfc09))
* **api:** standing permissions, task- or app-scoped, and a judge that reads the chat in order ([#2009](https://github.com/theexperiencecompany/gaia/issues/2009)) ([9ee97d4](https://github.com/theexperiencecompany/gaia/commit/9ee97d4d41192eefe0b5905e1d6f1af823d94499))
* **api:** thread todos stay quiet when they resolve, and reopen when the thread comes back ([#1688](https://github.com/theexperiencecompany/gaia/issues/1688)) ([b455c9d](https://github.com/theexperiencecompany/gaia/commit/b455c9dbded8e1dfa893ae8d549a24532acb1f84))
* **api:** tool cards older than 30 days drop their stored outputs and thinking ([#1979](https://github.com/theexperiencecompany/gaia/issues/1979)) ([13e6dee](https://github.com/theexperiencecompany/gaia/commit/13e6deeb49c0432be21d526bfe12746cc40d28b7))
* **bots:** render interactive tool cards on the conversation runtime ([#2085](https://github.com/theexperiencecompany/gaia/issues/2085)) ([743a0f0](https://github.com/theexperiencecompany/gaia/commit/743a0f05868cf71a7f7d5fba5c6b61b52cb91e63))
* **briefing:** briefing:sent says when code salvaged the composition or the voice ([#1915](https://github.com/theexperiencecompany/gaia/issues/1915)) ([6c14938](https://github.com/theexperiencecompany/gaia/commit/6c14938d755da084a5c29be7fb642dc3908113f6))
* **briefing:** daily and weekly briefs, heygaia.link sharing, and OpenUI artifacts ([#1853](https://github.com/theexperiencecompany/gaia/issues/1853)) ([b0c7d7c](https://github.com/theexperiencecompany/gaia/commit/b0c7d7c38edec5d4d4e7a1b497b792efe5b925ec))
* **browser:** Jev behind the BROWSER_JEV experimental flag, off by default ([#1601](https://github.com/theexperiencecompany/gaia/issues/1601)) ([8344553](https://github.com/theexperiencecompany/gaia/commit/8344553f9e5bd5b3d640bd5c7c43701748e30a1c))
* **browser:** run the Chromium host on Fortress as an opt-in alternative ([#1610](https://github.com/theexperiencecompany/gaia/issues/1610)) ([0c4cea5](https://github.com/theexperiencecompany/gaia/commit/0c4cea5b599e8f27dd4ce93a6873ce6074745c1c))
* **browser:** send every browser host engine through a configurable egress proxy ([#2101](https://github.com/theexperiencecompany/gaia/issues/2101)) ([ea7134f](https://github.com/theexperiencecompany/gaia/commit/ea7134f379276c52620e234a9cb6463f891af90c))
* **ci:** nx decides what CI runs; stop the self-made flakes and silent passes ([#1569](https://github.com/theexperiencecompany/gaia/issues/1569)) ([c722c9c](https://github.com/theexperiencecompany/gaia/commit/c722c9c021df2a050773dfe34cb2d9040bed2aeb))
* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))
* **delivery:** presence-aware, one-place proactive messaging ([#1523](https://github.com/theexperiencecompany/gaia/issues/1523)) ([39887cf](https://github.com/theexperiencecompany/gaia/commit/39887cfe9e9fe0b6c7a1fe5daa916cf09eac2b2f))
* **evals:** the trigger gate's accuracy on 420 labelled emails, regraded in CI ([#1658](https://github.com/theexperiencecompany/gaia/issues/1658)) ([5bc4c7b](https://github.com/theexperiencecompany/gaia/commit/5bc4c7b6c8cd2d191c256a160b70ee261975bfe1))
* **inbox:** JEV buckets the desk's mail into reply, waiting, act, fyi and junk; gate skips stay bounded ([#1667](https://github.com/theexperiencecompany/gaia/issues/1667)) ([29f0697](https://github.com/theexperiencecompany/gaia/commit/29f0697a512c1d0fcd8037c49e2795f21073bbe3))
* **inbox:** one JEV verdict per email, read by the desk gate on arrival and by the sweep ([#1671](https://github.com/theexperiencecompany/gaia/issues/1671)) ([f22cfd0](https://github.com/theexperiencecompany/gaia/commit/f22cfd029d0d119f06d68c187118cdbd9ab1ded5))
* **notifications:** notifications expire 90 days after they are created ([#1973](https://github.com/theexperiencecompany/gaia/issues/1973)) ([441b55a](https://github.com/theexperiencecompany/gaia/commit/441b55af64c00bf16a60410a3679e0abb11216bf))
* **observability:** every alert rule reaches prod, every user-facing failure has a signal, and alerts name what broke ([#1911](https://github.com/theexperiencecompany/gaia/issues/1911)) ([e8ea875](https://github.com/theexperiencecompany/gaia/commit/e8ea8752ea7eda08d6a0d36681ebf7fb41553e32))
* **onboarding:** ask where the user heard about GAIA ([#1967](https://github.com/theexperiencecompany/gaia/issues/1967)) ([197f123](https://github.com/theexperiencecompany/gaia/commit/197f123ee928733f96d947979a43bd7066749f02))
* **onboarding:** first conversations users can trust, in their language ([#1584](https://github.com/theexperiencecompany/gaia/issues/1584)) ([9326f82](https://github.com/theexperiencecompany/gaia/commit/9326f82aaf40dfd220c99d8fb7d9a1ff6ea0b241))
* one API process, hosted memory embeddings, every vector in Postgres (pgvector) ([#2119](https://github.com/theexperiencecompany/gaia/issues/2119)) ([ab81e02](https://github.com/theexperiencecompany/gaia/commit/ab81e0251c4d6b95b10d2d19a60f612f4c2c8ed6))
* **payments:** open Dodo checkout as one page, wallets first ([#1657](https://github.com/theexperiencecompany/gaia/issues/1657)) ([68789b8](https://github.com/theexperiencecompany/gaia/commit/68789b8a94eb0ad576fc4368a5f43fe81f05e1ab))
* **playbooks:** a playbook is picked from the run record, not retyped ([#1619](https://github.com/theexperiencecompany/gaia/issues/1619)) ([0e7d4f5](https://github.com/theexperiencecompany/gaia/commit/0e7d4f51b7cc2c9bd7bce871cfb48f1a5224a005))
* **playbooks:** a workflow is asked on every run until it has a playbook ([#1608](https://github.com/theexperiencecompany/gaia/issues/1608)) ([6c58ac7](https://github.com/theexperiencecompany/gaia/commit/6c58ac783b2f50368f491ded4c60f0a884b92a1e))
* **playbooks:** every prod write since September replays in CI; the first refusal pages ([#1620](https://github.com/theexperiencecompany/gaia/issues/1620)) ([d444347](https://github.com/theexperiencecompany/gaia/commit/d44434748e6f72d82ad6b122af93cb10da721f52))
* **settings:** open a linked Telegram, WhatsApp or iMessage chat from linked accounts ([#1633](https://github.com/theexperiencecompany/gaia/issues/1633)) ([b6eb365](https://github.com/theexperiencecompany/gaia/commit/b6eb36542021563f8dfbaa855b9763f0ce4f955e))
* **settings:** quiet hours are the user's own, set on a noon-to-noon slider ([#1664](https://github.com/theexperiencecompany/gaia/issues/1664)) ([074b108](https://github.com/theexperiencecompany/gaia/commit/074b1089d6e92d0b64988fbcdbf4b53f13db9939))
* **todos:** give every tracked todo its own chat, led by what woke each run ([#1561](https://github.com/theexperiencecompany/gaia/issues/1561)) ([7fa8464](https://github.com/theexperiencecompany/gaia/commit/7fa84648be37066f58b4929dc0f8a0c468d8f1f9))
* **todos:** the Inbox desk wakes only for mail that may need you ([#1659](https://github.com/theexperiencecompany/gaia/issues/1659)) ([363779f](https://github.com/theexperiencecompany/gaia/commit/363779f4befa5088046e5cb2ac7607e9af298ea6))
* **triggers:** quiet hours hold what can wait and let through what cannot ([#1655](https://github.com/theexperiencecompany/gaia/issues/1655)) ([e672187](https://github.com/theexperiencecompany/gaia/commit/e672187cc7aeb91ebe61578a9794963edabe768c))
* **triggers:** trigger gates, one JEV check before a triggered run ([#1654](https://github.com/theexperiencecompany/gaia/issues/1654)) ([0cb2c04](https://github.com/theexperiencecompany/gaia/commit/0cb2c043ccf66602edc035966102bc630fc22ad3))
* **web:** see, edit and turn off a job's Runs only when rule ([#1661](https://github.com/theexperiencecompany/gaia/issues/1661)) ([e89213c](https://github.com/theexperiencecompany/gaia/commit/e89213c039dfe86ae238d1d0bdf0cbc8b896243a))
* **web:** the visible fixes from the heygaia.io audit ([#1539](https://github.com/theexperiencecompany/gaia/issues/1539)) ([fc67d3d](https://github.com/theexperiencecompany/gaia/commit/fc67d3d8301634b4cd807ab6e3a5ee8c18861bc1))
* **workflows:** GAIA writes a job's Runs only when condition as it creates it ([#1660](https://github.com/theexperiencecompany/gaia/issues/1660)) ([6beec4d](https://github.com/theexperiencecompany/gaia/commit/6beec4d9752b9c504d20bd6eb68907f8cc180343))
* **workflows:** Meeting Reminder and Meeting Briefing ship with a playbook; a dry run reads but never acts ([#1622](https://github.com/theexperiencecompany/gaia/issues/1622)) ([4d56b4e](https://github.com/theexperiencecompany/gaia/commit/4d56b4ed631351e985f097808ee8abd89c625122))


### Bug Fixes

* **agents:** a busy executor's absorbed user messages get their own request ceiling, and bulk reading goes to spawns ([#1752](https://github.com/theexperiencecompany/gaia/issues/1752)) ([acfce66](https://github.com/theexperiencecompany/gaia/commit/acfce665786b3ed1b9cbd8d84d34f1611b9b5b83))
* **agents:** a fresh sign-in link for an added MCP server asks no approval, no probe sends or unrequested keys, and the tap-back waits out JEV's tail ([#1974](https://github.com/theexperiencecompany/gaia/issues/1974)) ([9d59086](https://github.com/theexperiencecompany/gaia/commit/9d5908678b59692417cc6ca8a52ed2077d7ca276))
* **agents:** accept the tool inputs models actually send; one source for the playbook brief's shape ([#1580](https://github.com/theexperiencecompany/gaia/issues/1580)) ([2249885](https://github.com/theexperiencecompany/gaia/commit/22498859640ef9d954f476474d05e14e96a80bde))
* **agents:** an invalid tool call's error names its fields, bounded, never echoing the input ([#2090](https://github.com/theexperiencecompany/gaia/issues/2090)) ([1a0c627](https://github.com/theexperiencecompany/gaia/commit/1a0c627b0d706cb7735670c48a1d40718fb025fc))
* **agents:** comms hands passing details to running work instead of promising to remember them ([#1711](https://github.com/theexperiencecompany/gaia/issues/1711)) ([fc45824](https://github.com/theexperiencecompany/gaia/commit/fc45824bd5c3d85ca05b3952e59b106469de380e))
* **agents:** every model call extends the previous one on its thread, on every provider ([#1678](https://github.com/theexperiencecompany/gaia/issues/1678)) ([c4817a2](https://github.com/theexperiencecompany/gaia/commit/c4817a2f151015e252f81eeeaa1933a06c4f2b12))
* **agents:** every provider gets each tool call followed by exactly its results ([#1975](https://github.com/theexperiencecompany/gaia/issues/1975)) ([1880942](https://github.com/theexperiencecompany/gaia/commit/1880942eb13f2dd582302539234d7a7d164fdc44))
* **agents:** fold a worker's history, not its fixed prefix ([#2114](https://github.com/theexperiencecompany/gaia/issues/2114)) ([bf31816](https://github.com/theexperiencecompany/gaia/commit/bf31816b39c4238eedf1a6d456de48a03c3730c4))
* **agents:** keep directive tags and tool narration out of replies ([#1547](https://github.com/theexperiencecompany/gaia/issues/1547)) ([15b8b3f](https://github.com/theexperiencecompany/gaia/commit/15b8b3f4730d936ca4cc2d5e0115ce3f9d627a91))
* **agents:** long runs keep results through a fold, take bulk data in one step, and resume past their time slot ([#2116](https://github.com/theexperiencecompany/gaia/issues/2116)) ([ced1093](https://github.com/theexperiencecompany/gaia/commit/ced10932d9646a8e8a6eb4d5dfe9a62863cebc5c))
* **agents:** sweeps go to subagents that can finish them, with their integrations already active ([#1680](https://github.com/theexperiencecompany/gaia/issues/1680)) ([b9a8323](https://github.com/theexperiencecompany/gaia/commit/b9a8323d6f06059911dcf9104de24cbfd723578b))
* **analytics:** accept base64 "=" padding in Identifier so padded WhatsApp message ids stop 500ing bot turns ([#2044](https://github.com/theexperiencecompany/gaia/issues/2044)) ([c5d398a](https://github.com/theexperiencecompany/gaia/commit/c5d398a681a4915668c64c42dd8807c8e951889f))
* **analytics:** count agent-made reminders, name the plan on subscription events, drop bot chat double events ([#1607](https://github.com/theexperiencecompany/gaia/issues/1607)) ([adc60b2](https://github.com/theexperiencecompany/gaia/commit/adc60b2389eb0e41c324b1deca9b49b120fe1d76))
* **analytics:** one emitter per server event, and every event declares its e2e coverage ([#1721](https://github.com/theexperiencecompany/gaia/issues/1721)) ([c6f9781](https://github.com/theexperiencecompany/gaia/commit/c6f9781f177c8ae097f97ddd37f4c6f3799ed945))
* **analytics:** user:active means the user used GAIA, not that they signed up or hit the paywall ([#1623](https://github.com/theexperiencecompany/gaia/issues/1623)) ([6d447e7](https://github.com/theexperiencecompany/gaia/commit/6d447e7d85d7afb86f8ae418e4f1ada6c3a3d329))
* **api:** a Gemini embedding rate-limit blip no longer loses tool discovery ([#1925](https://github.com/theexperiencecompany/gaia/issues/1925)) ([c74c5fb](https://github.com/theexperiencecompany/gaia/commit/c74c5fb455cb26f2e62dd4a425729ebc6b2bd457))
* **api:** a malformed document id reads as not found instead of ending the agent turn ([#1922](https://github.com/theexperiencecompany/gaia/issues/1922)) ([835540e](https://github.com/theexperiencecompany/gaia/commit/835540e817c630ce5b1d00da892526f6c060b66a))
* **api:** a stored tool card keeps at most a bounded share of outputs and thinking ([#1971](https://github.com/theexperiencecompany/gaia/issues/1971)) ([48ea9dd](https://github.com/theexperiencecompany/gaia/commit/48ea9dd3e32df1a178ac5255cc641c6b19ceef37))
* **api:** a tool card keeps at most the output the model is given, and says when it was cut ([#1954](https://github.com/theexperiencecompany/gaia/issues/1954)) ([5d4073a](https://github.com/theexperiencecompany/gaia/commit/5d4073ad2d5f2189fbe5b1aec400d4b38d0f146d))
* **api:** accept the desk bucket as a Gmail fetch field so Inbox desk runs stop failing validation ([#2047](https://github.com/theexperiencecompany/gaia/issues/2047)) ([d9b0b38](https://github.com/theexperiencecompany/gaia/commit/d9b0b38cc2e554cd7fa1679e72e5996d9ce2ebd3))
* **api:** an approved browser task runs instead of failing at the redeem ([#2045](https://github.com/theexperiencecompany/gaia/issues/2045)) ([571ec3e](https://github.com/theexperiencecompany/gaia/commit/571ec3e76d1142382b4865e3566d5c0272937750))
* **api:** an expired MCP session reconnects instead of failing every call ([#1931](https://github.com/theexperiencecompany/gaia/issues/1931)) ([d9be8c2](https://github.com/theexperiencecompany/gaia/commit/d9be8c2b4b6cc1c77d1988b5a0197d9b06eb7aa7))
* **api:** analytics_ops loads scripts/ci/analytics.py with its import path; api tests re-run when it changes ([#1825](https://github.com/theexperiencecompany/gaia/issues/1825)) ([2f075fb](https://github.com/theexperiencecompany/gaia/commit/2f075fbed3f61a6e1c8493560334014198749f73))
* **api:** connecting an MCP integration from a chat app works without a GAIA login in the browser ([#1960](https://github.com/theexperiencecompany/gaia/issues/1960)) ([1b9d5e0](https://github.com/theexperiencecompany/gaia/commit/1b9d5e000d05d387afafeb1d7fe543f10049dfb7))
* **api:** conversation store errors and exhausted model fallbacks log what failed ([#1950](https://github.com/theexperiencecompany/gaia/issues/1950)) ([fa807b3](https://github.com/theexperiencecompany/gaia/commit/fa807b344c4c582a2108ef34c84102d614a255a4))
* **api:** every write to a published integration or workflow rebuilds its public pages ([#1943](https://github.com/theexperiencecompany/gaia/issues/1943)) ([6dd943d](https://github.com/theexperiencecompany/gaia/commit/6dd943dd86d9f64f5f68db4b5b9b692c1de0a6f5))
* **api:** failed MCP tool calls and successful LLM calls log what an incident needs ([#1986](https://github.com/theexperiencecompany/gaia/issues/1986)) ([2ecc011](https://github.com/theexperiencecompany/gaia/commit/2ecc011cd7ed750a965545691d7d661ce7041935))
* **api:** failed MCP tool calls and successful LLM calls log what an incident needs; interrogate reads [@with](https://github.com/with)_doc ([2ecc011](https://github.com/theexperiencecompany/gaia/commit/2ecc011cd7ed750a965545691d7d661ce7041935))
* **api:** keep rate limiting up during a Redis outage instead of crashing every request ([#1498](https://github.com/theexperiencecompany/gaia/issues/1498)) ([bee2e4d](https://github.com/theexperiencecompany/gaia/commit/bee2e4d02fe0f9091de556d45861293b4eec65dc))
* **api:** move workflows on the retired email and calendar triggers to their successors ([#1850](https://github.com/theexperiencecompany/gaia/issues/1850)) ([046dfaf](https://github.com/theexperiencecompany/gaia/commit/046dfaf4ef99309f704d6df979ce3dd5e2acb3e1))
* **api:** read Composio's messageId spelling as the Gmail id field ([#1751](https://github.com/theexperiencecompany/gaia/issues/1751)) ([fea37f6](https://github.com/theexperiencecompany/gaia/commit/fea37f6655d6a04b77055e8a7ca485b5707c0267))
* **api:** return Gmail draft and message readbacks as Composio sends them ([#1770](https://github.com/theexperiencecompany/gaia/issues/1770)) ([9316150](https://github.com/theexperiencecompany/gaia/commit/9316150bd6f3ee9b13aa3202fba406df765f1d2a))
* **api:** run chat and agents on OpenAI with OpenRouter fallback, and make Workers AI opt-in ([#1808](https://github.com/theexperiencecompany/gaia/issues/1808)) ([4af4cb4](https://github.com/theexperiencecompany/gaia/commit/4af4cb488da09b30171b8929130734b6e5f0a08f))
* **api:** run the fast lane's word search during the semantic wait ([#1852](https://github.com/theexperiencecompany/gaia/issues/1852)) ([a4ba804](https://github.com/theexperiencecompany/gaia/commit/a4ba8049379a70380fb30efacd8bef449630c59f))
* **api:** stop runaway todo workflows, duplicate meeting fires and repeated unread pages ([#1581](https://github.com/theexperiencecompany/gaia/issues/1581)) ([0620ed0](https://github.com/theexperiencecompany/gaia/commit/0620ed0cb22234132ae3d59c334d7df31c29e477))
* **api:** the last-active backfill skips usage metered to non-user actors ([#1894](https://github.com/theexperiencecompany/gaia/issues/1894)) ([76ec6cc](https://github.com/theexperiencecompany/gaia/commit/76ec6cc428f5da00058129c0e1975aa4e3372e23))
* **api:** the last-active backfill skips usage metered to non-user actors instead of crashing the release ([76ec6cc](https://github.com/theexperiencecompany/gaia/commit/76ec6cc428f5da00058129c0e1975aa4e3372e23))
* **api:** the server-URL backfill ends when rows stay keyless ([#2080](https://github.com/theexperiencecompany/gaia/issues/2080)) ([b15d76e](https://github.com/theexperiencecompany/gaia/commit/b15d76e0250c29e9c76f895b090216cc7acd0f59))
* **api:** tool search works for an MCP server whose address has dots ([#1940](https://github.com/theexperiencecompany/gaia/issues/1940)) ([0722abf](https://github.com/theexperiencecompany/gaia/commit/0722abf9be80c3e71f80e98f0e0fcbe9d29c3ee3))
* **backfill:** ask OpenRouter only about the generation ids it issued ([#2070](https://github.com/theexperiencecompany/gaia/issues/2070)) ([51a3dd2](https://github.com/theexperiencecompany/gaia/commit/51a3dd2a31f26ef026b07e16ba1ba336cf387079))
* **bots:** a reaction the bot had not placed is placed once after a restart ([#1962](https://github.com/theexperiencecompany/gaia/issues/1962)) ([cec9faa](https://github.com/theexperiencecompany/gaia/commit/cec9faaeb8dc603df4a0a3725fd07e40c43c9a25))
* **bots:** adopt session artifacts when a bot conversation doc is recreated ([#2106](https://github.com/theexperiencecompany/gaia/issues/2106)) ([40f10cb](https://github.com/theexperiencecompany/gaia/commit/40f10cb6acb27cb60d1b48e2b60f8f169b415a84))
* **bots:** point every bot link at one set of handles ([#1672](https://github.com/theexperiencecompany/gaia/issues/1672)) ([68858b3](https://github.com/theexperiencecompany/gaia/commit/68858b3cc47eacf4552a860e09050958500231e1))
* **bots:** unlinking a platform account ends its bot sessions ([#1649](https://github.com/theexperiencecompany/gaia/issues/1649)) ([72c8472](https://github.com/theexperiencecompany/gaia/commit/72c84721e5499bff120b6948801eb039d920e6f7))
* **briefing:** a brief shows what needs the user, in words a stranger can read ([#1985](https://github.com/theexperiencecompany/gaia/issues/1985)) ([079e526](https://github.com/theexperiencecompany/gaia/commit/079e52670a31c9c0a6c05099fef125e4ba4b546e))
* **briefing:** a brief's fire no longer leaves an empty "Daily Briefing" chat beside Briefings ([#1999](https://github.com/theexperiencecompany/gaia/issues/1999)) ([47bbb24](https://github.com/theexperiencecompany/gaia/commit/47bbb2441ab9d7ac6e4925bbcaaee76197d45ab7))
* **briefing:** a few characters over never drop a brief item, the schema states the limits, and a salvage is a warning ([#2057](https://github.com/theexperiencecompany/gaia/issues/2057)) ([9d7238c](https://github.com/theexperiencecompany/gaia/commit/9d7238cd7830b4f36f275dc994d98b113f2b7da6))
* **briefing:** a held schema carries no size caps, and scouts fall back off a rate-limited provider ([a0274fc](https://github.com/theexperiencecompany/gaia/commit/a0274fce66c58afe8df12ede22a93cd545e95e04))
* **briefing:** a read-only scout run refuses a gated call before the approval ledger ([#1920](https://github.com/theexperiencecompany/gaia/issues/1920)) ([a9e87fe](https://github.com/theexperiencecompany/gaia/commit/a9e87fe8353adf438b3bf128f370295dfc9e9c26))
* **briefing:** brief emails load a compact image and open on one subject, and a quiet note lists unread apps in a line ([fe35b60](https://github.com/theexperiencecompany/gaia/commit/fe35b60798d5440d308618db1f58d72449f2e169))
* **briefing:** brief emails load a compact image, open on one subject, and a quiet note lists unread apps in a line ([#1952](https://github.com/theexperiencecompany/gaia/issues/1952)) ([fe35b60](https://github.com/theexperiencecompany/gaia/commit/fe35b60798d5440d308618db1f58d72449f2e169))
* **briefing:** briefs cover every app, never report stale items as new, and share scout setup across users ([#2031](https://github.com/theexperiencecompany/gaia/issues/2031)) ([057d690](https://github.com/theexperiencecompany/gaia/commit/057d690fc2e4c6e359d180839e485b7af2259b02))
* **briefing:** headlines are sent back, not cut at their limit; scouts fall back off a rate-limited provider ([#1896](https://github.com/theexperiencecompany/gaia/issues/1896)) ([a0274fc](https://github.com/theexperiencecompany/gaia/commit/a0274fce66c58afe8df12ede22a93cd545e95e04))
* **briefing:** queue workflows the release arms, reclaim a killed release's claim, split render tests into their own slice ([#1899](https://github.com/theexperiencecompany/gaia/issues/1899)) ([69aa472](https://github.com/theexperiencecompany/gaia/commit/69aa472cc759d34a06b2297621bd587b597ac7e4))
* **browser:** browser form runs finish the form, look values up first, and message once ([#2083](https://github.com/theexperiencecompany/gaia/issues/2083)) ([d5b120b](https://github.com/theexperiencecompany/gaia/commit/d5b120b3fb2e7e574541eaa291a77c8a61ee982b))
* **browser:** hand over signed-out 404s, stop unattended reruns of blocked runs, refuse private hosts ([#2099](https://github.com/theexperiencecompany/gaia/issues/2099)) ([29f3b06](https://github.com/theexperiencecompany/gaia/commit/29f3b06c46b55f9c9e9636348b77a660c4b2f7b1))
* **browser:** serve the live view under /api/v1 so its socket upgrades behind every proxy ([#1578](https://github.com/theexperiencecompany/gaia/issues/1578)) ([35625ca](https://github.com/theexperiencecompany/gaia/commit/35625ca019f70c057165ac0a95d2c26780bacba8))
* **browser:** the live view names the page it shows, and a viewer that left is not closed twice ([#1833](https://github.com/theexperiencecompany/gaia/issues/1833)) ([3371aac](https://github.com/theexperiencecompany/gaia/commit/3371aacf0b47ef8c13c13904e060af3facff6eb7))
* **calendar:** an event that no longer exists is a not-found result, not a tool error ([#2058](https://github.com/theexperiencecompany/gaia/issues/2058)) ([546d743](https://github.com/theexperiencecompany/gaia/commit/546d74356c79abae6d01841acafc0714ccdfca30))
* **calendar:** read the primary calendar when the stored selection is the "primary" alias ([#1817](https://github.com/theexperiencecompany/gaia/issues/1817)) ([2b777e0](https://github.com/theexperiencecompany/gaia/commit/2b777e09d8eea164977bde32f2aa5a7f419bb624))
* **chat:** bot DM chats stay cached and sync incrementally instead of reloading in full ([#1691](https://github.com/theexperiencecompany/gaia/issues/1691)) ([3f85a3f](https://github.com/theexperiencecompany/gaia/commit/3f85a3f40c898a8319641af3f6225dca87eee365))
* **chat:** cap conversation history so a thread can't outgrow Mongo ([#1551](https://github.com/theexperiencecompany/gaia/issues/1551)) ([c98a708](https://github.com/theexperiencecompany/gaia/commit/c98a7089334e0f9d48771c657617113a1026534d))
* **checkout:** keep the Dodo overlay in the app and never strand a payer ([#1587](https://github.com/theexperiencecompany/gaia/issues/1587)) ([ae8550b](https://github.com/theexperiencecompany/gaia/commit/ae8550bc4f5da7ae743ae24e6baac4ab06e89bbc))
* **ci:** let a browser-stack scenario pass on its flake-gate rerun ([#1634](https://github.com/theexperiencecompany/gaia/issues/1634)) ([bec8727](https://github.com/theexperiencecompany/gaia/commit/bec8727f7eefb38048b02ac041d3be5663793a1d))
* **ci:** stop six tooling traps agents hit landing a stacked PR ([#1730](https://github.com/theexperiencecompany/gaia/issues/1730)) ([7371fe8](https://github.com/theexperiencecompany/gaia/commit/7371fe8250245ff8d5fe1c5ae665575eb4910aa8))
* **ci:** the browser stack's scripted wait lasts the second its patience counts ([#1642](https://github.com/theexperiencecompany/gaia/issues/1642)) ([13d0394](https://github.com/theexperiencecompany/gaia/commit/13d0394b225903040139c1b3ee483c4dfd88d724))
* **ci:** the Obscura compat probe never compares a site that refused both engines ([#2107](https://github.com/theexperiencecompany/gaia/issues/2107)) ([b76f5e9](https://github.com/theexperiencecompany/gaia/commit/b76f5e9df17e77fad4c488531d6a9328f80274c4))
* **comms:** a message named while not open is the model's refusal to read, not a raised tool error ([#2060](https://github.com/theexperiencecompany/gaia/issues/2060)) ([f7048ad](https://github.com/theexperiencecompany/gaia/commit/f7048ad5ba446d18bfafe4bd50aec888ebce3152))
* **comms:** one GAIA that reacts instead of replying "on it" and never claims unconfirmed work ([#1669](https://github.com/theexperiencecompany/gaia/issues/1669)) ([254537b](https://github.com/theexperiencecompany/gaia/commit/254537b4982dc1d6b2752516a5a3ba8bfd161407))
* **comms:** production comms back on gpt-5.6-luna ([#1600](https://github.com/theexperiencecompany/gaia/issues/1600)) ([912b6f8](https://github.com/theexperiencecompany/gaia/commit/912b6f8cc334708d6bd48f49f9c945c599433090))
* **comms:** production comms on DeepSeek V4.1 Flash, answers instead of status reports (GAIA-719) ([#1579](https://github.com/theexperiencecompany/gaia/issues/1579)) ([948df27](https://github.com/theexperiencecompany/gaia/commit/948df27e2b2c538301af9c1ca8c8f59f0dbc2be2))
* **composio:** give header-style Composio arguments a Python name so the Dropbox toolkit loads ([#2054](https://github.com/theexperiencecompany/gaia/issues/2054)) ([0557244](https://github.com/theexperiencecompany/gaia/commit/0557244ca3244fbfe10e589112b060a4d3222078))
* **conversation:** a background browser run is no longer logged lost by the sweep while it runs ([#1874](https://github.com/theexperiencecompany/gaia/issues/1874)) ([e381277](https://github.com/theexperiencecompany/gaia/commit/e381277ea7176db40a2f684db0844b6ec628e306))
* **conversation:** a background run proves itself alive before its work is logged ([#1875](https://github.com/theexperiencecompany/gaia/issues/1875)) ([a27ce95](https://github.com/theexperiencecompany/gaia/commit/a27ce959f575d6a9d12b5680615fece86b867749))
* **conversation:** finished work always reaches the reply, and approval acks read naturally ([#2012](https://github.com/theexperiencecompany/gaia/issues/2012)) ([e7b827d](https://github.com/theexperiencecompany/gaia/commit/e7b827da669bd17290eed1917663c6a5d8eacf5d))
* **conversation:** let a playbook replay start in a brand-new workflow conversation ([#2053](https://github.com/theexperiencecompany/gaia/issues/2053)) ([c02db38](https://github.com/theexperiencecompany/gaia/commit/c02db38b2c093bae1eb55bb84c1dbb452821d381))
* **conversation:** workflow fires reach the executor again ([#1872](https://github.com/theexperiencecompany/gaia/issues/1872)) ([63951b7](https://github.com/theexperiencecompany/gaia/commit/63951b7e80adfaf176616ac6cbc8574ad039a487))
* **deps:** bump litellm to 1.103 for GHSA-g5ff-637f-6q2m and CVE-2026-114612 ([1167f77](https://github.com/theexperiencecompany/gaia/commit/1167f7700ecf76468510aa56928a81f40066a6ca))
* **deps:** bump litellm to 1.103 for two security advisories ([#1555](https://github.com/theexperiencecompany/gaia/issues/1555)) ([1167f77](https://github.com/theexperiencecompany/gaia/commit/1167f7700ecf76468510aa56928a81f40066a6ca))
* **deps:** bump Python packages past open Dependabot advisories ([#1628](https://github.com/theexperiencecompany/gaia/issues/1628)) ([73bb7bb](https://github.com/theexperiencecompany/gaia/commit/73bb7bb445b0e648ee8247255f7e4f657f91f258))
* **deps:** wcmatch 11.2 closes CVE-2026-132276 ([#1862](https://github.com/theexperiencecompany/gaia/issues/1862)) ([e6b54c6](https://github.com/theexperiencecompany/gaia/commit/e6b54c64065bdf8e3012ed28c0bbafb20b14563f))
* **device-bridge:** a dropped device socket fails its in-flight calls at once instead of after 120s ([#1924](https://github.com/theexperiencecompany/gaia/issues/1924)) ([e7242a5](https://github.com/theexperiencecompany/gaia/commit/e7242a58a8e72963a7affd532dc953223630c5f7))
* **dev:** resolve mise test:one paths from the directory it was run in ([#1855](https://github.com/theexperiencecompany/gaia/issues/1855)) ([47a7630](https://github.com/theexperiencecompany/gaia/commit/47a7630e9d3dc835a05659f1e60f04c014ddb57c))
* **docker:** ship Fortress only in a separate gaia-fortress image ([#1698](https://github.com/theexperiencecompany/gaia/issues/1698)) ([fecf936](https://github.com/theexperiencecompany/gaia/commit/fecf9368d0afb3063ea17fbc7fc6e0ab46d79ede))
* **executor:** a detached chat run carries its conversation's surface ([#2073](https://github.com/theexperiencecompany/gaia/issues/2073)) ([1cfa8b4](https://github.com/theexperiencecompany/gaia/commit/1cfa8b4befccda1ac660d68239b3ac5bf6bfe2cb))
* **executor:** a finished background result is never thrown away; Stop stops the run ([#1586](https://github.com/theexperiencecompany/gaia/issues/1586)) ([0a3a7e2](https://github.com/theexperiencecompany/gaia/commit/0a3a7e2873ddcd7c976b1c4535679667bc3a6e68))
* **executor:** a run whose finish save fails still hands late work to a new run ([#1963](https://github.com/theexperiencecompany/gaia/issues/1963)) ([f3367f9](https://github.com/theexperiencecompany/gaia/commit/f3367f964d3841800fdbc17cd9f4b5e85fe1b379))
* **gmail:** large fetches offload through compaction, not a private Gmail path ([#1635](https://github.com/theexperiencecompany/gaia/issues/1635)) ([013696a](https://github.com/theexperiencecompany/gaia/commit/013696aea6ab0340a3edb2f68492f8da1b8ba127))
* **image:** generate on gpt-image-2 and meter each image to its user ([#2079](https://github.com/theexperiencecompany/gaia/issues/2079)) ([05208b6](https://github.com/theexperiencecompany/gaia/commit/05208b625aa39edd46962f7b318e639530933786))
* inbox desk drafts first, background handoffs reach the user, "stop asking" grants permission, WorkOS impersonation ([#2092](https://github.com/theexperiencecompany/gaia/issues/2092)) ([ad3cb79](https://github.com/theexperiencecompany/gaia/commit/ad3cb799cde749e4cc8d18578c626bba97698219))
* **inbox-desk:** carry out the user's Standing rules on every desk run ([#2052](https://github.com/theexperiencecompany/gaia/issues/2052)) ([7a4e60b](https://github.com/theexperiencecompany/gaia/commit/7a4e60b9af4f9849b0dee4dd9ec5afaad59d4bf7))
* **inbox-desk:** hand the user's Standing rules to the mail subagent so the desk carries them out ([7a4e60b](https://github.com/theexperiencecompany/gaia/commit/7a4e60b9af4f9849b0dee4dd9ec5afaad59d4bf7))
* **inbox-desk:** keep the desk's cursors and asked-once questions out of the canvas ([#2059](https://github.com/theexperiencecompany/gaia/issues/2059)) ([95b8cbf](https://github.com/theexperiencecompany/gaia/commit/95b8cbf25dd051617325587dd6cffe09d2e5d0c0))
* **inbox-desk:** send a desk's findings now when today's brief has already gone ([#2055](https://github.com/theexperiencecompany/gaia/issues/2055)) ([5332566](https://github.com/theexperiencecompany/gaia/commit/533256653d08094c041e0250630107cbc7c27043))
* **inbox-desk:** the mail pass finishes on a 7-day inbox and skips a thread Gmail no longer has ([#1670](https://github.com/theexperiencecompany/gaia/issues/1670)) ([090519e](https://github.com/theexperiencecompany/gaia/commit/090519e15b79dd73888d19dd2594fe8478d0190f))
* **integrations:** a pasted MCP URL wins, and custom integrations publish from chat ([#2071](https://github.com/theexperiencecompany/gaia/issues/2071)) ([44031ec](https://github.com/theexperiencecompany/gaia/commit/44031ecab76280f313c1de0f931c839241c19803))
* **integrations:** connect links show what they connect, Dodo re-registers a forgotten client, and the clients use generated API types ([#1972](https://github.com/theexperiencecompany/gaia/issues/1972)) ([4c4f833](https://github.com/theexperiencecompany/gaia/commit/4c4f8331b6763ffecdb43037115dba0f494ea9bb))
* **integrations:** one connect card per run, then calls to that integration are refused ([#1583](https://github.com/theexperiencecompany/gaia/issues/1583)) ([60eb7c7](https://github.com/theexperiencecompany/gaia/commit/60eb7c7684cb5c3f6822885b5cb7a607c1b9a997))
* **integrations:** plain error copy when a connect fails ([#1662](https://github.com/theexperiencecompany/gaia/issues/1662)) ([7213bd1](https://github.com/theexperiencecompany/gaia/commit/7213bd19dc9ae18b79b9e2a17361ede264b6d227))
* **integrations:** point Yelp at production's Composio MCP server again ([#2056](https://github.com/theexperiencecompany/gaia/issues/2056)) ([b9c166b](https://github.com/theexperiencecompany/gaia/commit/b9c166b635e211afd162349f239115db60011901))
* **integrations:** standalone auth URLs for OAuth MCP reconnect (GAIA-712) ([#1476](https://github.com/theexperiencecompany/gaia/issues/1476)) ([c1213b5](https://github.com/theexperiencecompany/gaia/commit/c1213b54b49bc0fc5a56c48f3bcbff1185e4fd74))
* **integrations:** stop dialing two Composio servers we do not own ([#1536](https://github.com/theexperiencecompany/gaia/issues/1536)) ([7de1209](https://github.com/theexperiencecompany/gaia/commit/7de12097437ff282f6715b16a3ba05422d6bd72d))
* **llm-metering:** book the day-zero hello to onboarding and the title call to its user ([#2074](https://github.com/theexperiencecompany/gaia/issues/2074)) ([ead2c04](https://github.com/theexperiencecompany/gaia/commit/ead2c047ed102d6554e54843ce252f568825930b))
* **llm-metering:** book tracked-todo runs under a todo channel ([#2078](https://github.com/theexperiencecompany/gaia/issues/2078)) ([5766215](https://github.com/theexperiencecompany/gaia/commit/576621500f2c9da602cd06ec049ad49209181ca1))
* **llm-metering:** meter voice-note transcription by the seconds whisper-1 bills ([#2076](https://github.com/theexperiencecompany/gaia/issues/2076)) ([80616ec](https://github.com/theexperiencecompany/gaia/commit/80616ec46c0fa6711788f4ba58e48509bea73707))
* **llm-metering:** price BYOK OpenRouter calls at what the upstream billed, not the $0 fee ([#2062](https://github.com/theexperiencecompany/gaia/issues/2062)) ([6aa643d](https://github.com/theexperiencecompany/gaia/commit/6aa643d047e220a28dad460bd1daa61c2090f7f7))
* **llm-stub:** the scripted hand-off sends every argument call_executor requires ([#1679](https://github.com/theexperiencecompany/gaia/issues/1679)) ([af97e7a](https://github.com/theexperiencecompany/gaia/commit/af97e7adbacdb76f59cbd34a6632a00ca023bbef))
* **llm:** a stalled model stream falls back after 45 s instead of hanging to the invoke ceiling ([#1982](https://github.com/theexperiencecompany/gaia/issues/1982)) ([3a3392c](https://github.com/theexperiencecompany/gaia/commit/3a3392c2f52f79efcc9d3a0027498840951e1b3b))
* **llm:** failed model calls log their shape, Workers AI rate limits skip the retries and have an alert ([#1939](https://github.com/theexperiencecompany/gaia/issues/1939)) ([fd77f8c](https://github.com/theexperiencecompany/gaia/commit/fd77f8ca5dd0e32c4e4fc6826dec6dd6ef99c66e))
* **llm:** fall back to the JSON-schema lane when a structured reply is malformed ([#1511](https://github.com/theexperiencecompany/gaia/issues/1511)) ([d3b6f99](https://github.com/theexperiencecompany/gaia/commit/d3b6f99ccbf45203c048c63c29af3608c8934ed3))
* **llm:** provider routing belongs to the model it was chosen for ([#1673](https://github.com/theexperiencecompany/gaia/issues/1673)) ([ea97878](https://github.com/theexperiencecompany/gaia/commit/ea97878319f96bfb9d1719bb7e75d0f7219e4ebe))
* **llm:** retry and fall back on raw transient httpx errors ([#1495](https://github.com/theexperiencecompany/gaia/issues/1495)) ([85936f5](https://github.com/theexperiencecompany/gaia/commit/85936f572d9f1a889e96d3cc9c01d93bf3e08692))
* **llm:** summarize under gpt-6-luna's 272K price tier and bill past it at the long-context rate ([#2072](https://github.com/theexperiencecompany/gaia/issues/2072)) ([d04dea3](https://github.com/theexperiencecompany/gaia/commit/d04dea32e97178ff4bf231e92dc20003061b6855))
* **llm:** the provider warmup skips a lane nothing configures instead of failing it ([#2061](https://github.com/theexperiencecompany/gaia/issues/2061)) ([ae85455](https://github.com/theexperiencecompany/gaia/commit/ae8545591ab8903741764930ffc065dc446b56e1))
* **llm:** Workers AI's quirks live in its adapter, and a failed one-shot goes to another provider ([#1923](https://github.com/theexperiencecompany/gaia/issues/1923)) ([8f84198](https://github.com/theexperiencecompany/gaia/commit/8f84198a6d863db273cf8dfa975e5105713ee993))
* **mcp:** client metadata document's client_uri shares the client_id origin ([#2091](https://github.com/theexperiencecompany/gaia/issues/2091)) ([8a1563d](https://github.com/theexperiencecompany/gaia/commit/8a1563d8e801108f8ae41ae8499a25d2f4f46db9))
* **mcp:** keep OAuth grants refreshable and make their lifecycle visible ([#2122](https://github.com/theexperiencecompany/gaia/issues/2122)) ([c481601](https://github.com/theexperiencecompany/gaia/commit/c4816015ec44905b5222d63395016a5a0d60e7e4))
* **mcp:** OAuth and bearer tokens only travel to MCP servers over https, or plain http on the local network ([#1998](https://github.com/theexperiencecompany/gaia/issues/1998)) ([e77abb2](https://github.com/theexperiencecompany/gaia/commit/e77abb2f6847769e2765abac54c64f52813ea8f4))
* **mcp:** OAuth MCP integrations keep working past token expiry (metadata-document refresh, live-session refresh) ([#1976](https://github.com/theexperiencecompany/gaia/issues/1976)) ([2706341](https://github.com/theexperiencecompany/gaia/commit/2706341c2df64e3c1e68e0c096100dc26ba15e56))
* **memory:** let recall report its handled embedding failures ([#1497](https://github.com/theexperiencecompany/gaia/issues/1497)) ([ddf468f](https://github.com/theexperiencecompany/gaia/commit/ddf468f28d482a9e746b10681bd8c728b383ba87))
* **migration:** the catch-up drops messages the old build trimmed off a migrated array ([#1871](https://github.com/theexperiencecompany/gaia/issues/1871)) ([aefd68b](https://github.com/theexperiencecompany/gaia/commit/aefd68b8bd4ffdb132365c9a63ccf06e0299de76))
* **notion:** read databases and meeting-notes blocks in the shape Notion sends them ([#2049](https://github.com/theexperiencecompany/gaia/issues/2049)) ([59211ce](https://github.com/theexperiencecompany/gaia/commit/59211cec085011ef62bc1dace75b3936ec0577d3))
* **observability:** keep trace-export failures visible instead of muting the logger ([#1510](https://github.com/theexperiencecompany/gaia/issues/1510)) ([0c9f065](https://github.com/theexperiencecompany/gaia/commit/0c9f065ad559a8c06c7d802a66838365fedbf810))
* **onboarding:** one server event per wizard step, retrying answers save, wait for the bot link, log out ([#1591](https://github.com/theexperiencecompany/gaia/issues/1591)) ([735f860](https://github.com/theexperiencecompany/gaia/commit/735f8606c2cdfcabf67d2ee4470bc7f131d6c23a))
* **payments:** accept the payment fields Dodo sends as null ([#1488](https://github.com/theexperiencecompany/gaia/issues/1488)) ([685b784](https://github.com/theexperiencecompany/gaia/commit/685b78455b0a94489e85e607d457ea3a74bf07a8))
* **payments:** defer a Dodo webhook that beats its subscription.active instead of failing it ([#2051](https://github.com/theexperiencecompany/gaia/issues/2051)) ([03c0e45](https://github.com/theexperiencecompany/gaia/commit/03c0e459b127939dd2379ee06721ec3a4c22718b))
* **payments:** let a stuck webhook claim expire before the retries do ([#1542](https://github.com/theexperiencecompany/gaia/issues/1542)) ([32fc77f](https://github.com/theexperiencecompany/gaia/commit/32fc77fea5d2b55824a5ed3075fa80d24c17992c))
* **playbook:** a UTC timestamp ending in Z is the ISO layout; time_layout is an author-choice refusal ([#1675](https://github.com/theexperiencecompany/gaia/issues/1675)) ([9fe548d](https://github.com/theexperiencecompany/gaia/commit/9fe548d0a808385084d547e6b5d51e43d8b92060))
* **queue:** an overdue job runs now instead of failing to enqueue ([#2109](https://github.com/theexperiencecompany/gaia/issues/2109)) ([867446a](https://github.com/theexperiencecompany/gaia/commit/867446af50aed7bf8b3f033745fa98a915d48e4d))
* **render:** read a dead Playwright driver's error the moment it lands, and replace its browser on the next render ([#2063](https://github.com/theexperiencecompany/gaia/issues/2063)) ([529af9a](https://github.com/theexperiencecompany/gaia/commit/529af9a0c4c2b46135fce0e991a1b02683c231cd))
* **sandbox:** treat bash command timeouts as an expected outcome ([#1487](https://github.com/theexperiencecompany/gaia/issues/1487)) ([0b6ea26](https://github.com/theexperiencecompany/gaia/commit/0b6ea26666c0a01969dc227b525dd4d1fbeb2315))
* **scripts:** every API script boots through boot_process, enforced by a meta test ([#1995](https://github.com/theexperiencecompany/gaia/issues/1995)) ([4e29884](https://github.com/theexperiencecompany/gaia/commit/4e29884cf6c7bfd040f41842c367a805289d449d))
* **scripts:** the Inbox desk backfill boots the app and binds an analytics context, so it can run at all ([4080a5e](https://github.com/theexperiencecompany/gaia/commit/4080a5eadf800e078a8d374639c58122e8dad8ff))
* **scripts:** the Inbox desk backfill boots the app, so it can run at all ([#1988](https://github.com/theexperiencecompany/gaia/issues/1988)) ([4080a5e](https://github.com/theexperiencecompany/gaia/commit/4080a5eadf800e078a8d374639c58122e8dad8ff))
* **sentry:** attribute the wide event's user and group messages by their shape ([#1509](https://github.com/theexperiencecompany/gaia/issues/1509)) ([b0c311b](https://github.com/theexperiencecompany/gaia/commit/b0c311bac51f8fa89a72d3eb90ea35146fa3b1d2))
* **sentry:** stop forwarding mcp_use's own error lines to Sentry ([#1496](https://github.com/theexperiencecompany/gaia/issues/1496)) ([0e952fd](https://github.com/theexperiencecompany/gaia/commit/0e952fdb75b3335cda9648b05450715d63b7118c))
* **seo:** live-crawl findings after [#1797](https://github.com/theexperiencecompany/gaia/issues/1797), and no session-only calls for signed-out visitors ([#1822](https://github.com/theexperiencecompany/gaia/issues/1822)) ([494728e](https://github.com/theexperiencecompany/gaia/commit/494728e7373af05feac2c26e19003203b4ed4bdb))
* **seo:** real fixes for the squirrelscan Links, URL, Content, Images and title findings ([#1702](https://github.com/theexperiencecompany/gaia/issues/1702)) ([1d90922](https://github.com/theexperiencecompany/gaia/commit/1d90922d2f6bccb282875a82569f17b20b034ec4))
* **todos,memory:** capped scheduled todos wait for the reset; bound background sidecar calls ([#2050](https://github.com/theexperiencecompany/gaia/issues/2050)) ([c18ee49](https://github.com/theexperiencecompany/gaia/commit/c18ee498ee6968c0b82e88499aac24c176e3c7df))
* **todos:** a recurring todo blocked on the user stops repeating and holds on their answer ([#2067](https://github.com/theexperiencecompany/gaia/issues/2067)) ([587e41c](https://github.com/theexperiencecompany/gaia/commit/587e41c09bec0fba27f64fa3f3e788ca8d84fdf9))
* **todos:** a todo run takes a chat whose executor died, and a cancelled todo job stops its run ([#1964](https://github.com/theexperiencecompany/gaia/issues/1964)) ([1555da8](https://github.com/theexperiencecompany/gaia/commit/1555da861db6d775bf64c9f5c7d1a230dfceb296))
* **todos:** Standing rules hold only the user's words; a background run cannot change them ([#2068](https://github.com/theexperiencecompany/gaia/issues/2068)) ([69e0f5d](https://github.com/theexperiencecompany/gaia/commit/69e0f5d340ba12b9180e1f0b6a133758db521e85))
* **tooling:** commit hooks take seconds, not minutes ([#2126](https://github.com/theexperiencecompany/gaia/issues/2126)) ([b0859a6](https://github.com/theexperiencecompany/gaia/commit/b0859a6fa4a4b3348e78f8f13c3da6cd1bbe0f25))
* **tooling:** fresh-worktree hooks and ci:local name the install command instead of crashing ([#1823](https://github.com/theexperiencecompany/gaia/issues/1823)) ([0b06f8e](https://github.com/theexperiencecompany/gaia/commit/0b06f8e5035047871087702843c7c24533daead8))
* **triggers:** calendar "N minutes before" triggers fire N minutes before, not at Composio's 10-minute default ([#1984](https://github.com/theexperiencecompany/gaia/issues/1984)) ([9011b87](https://github.com/theexperiencecompany/gaia/commit/9011b87083f9e9d77d62d69481ec1740e926235a))
* **triggers:** calendar triggers use the pinned Composio field names, and the re-registration script boots and fails loud ([#1994](https://github.com/theexperiencecompany/gaia/issues/1994)) ([d0b32dc](https://github.com/theexperiencecompany/gaia/commit/d0b32dcb3817e4f3b771abc595871c55fc667cbe))
* **triggers:** refuse a second watch on the outside object a todo owns ([#2064](https://github.com/theexperiencecompany/gaia/issues/2064)) ([27f5795](https://github.com/theexperiencecompany/gaia/commit/27f5795c2f5785da7d0dc30a69a1e26ee999a2c1))
* usage stops at 100% of the monthly allowance with a clear reset date; visible attachment limits ([#1582](https://github.com/theexperiencecompany/gaia/issues/1582)) ([fcfa685](https://github.com/theexperiencecompany/gaia/commit/fcfa6850cafff3a21fa27d7148b57bcde0f85618))
* **usage:** budget-wall cards name the wall that bound, and bots relay its message ([#1663](https://github.com/theexperiencecompany/gaia/issues/1663)) ([f97cea1](https://github.com/theexperiencecompany/gaia/commit/f97cea101c56c03adb9ec265dffbc6938f9007f3))
* **voice:** route each room to its own environment's agent and speak backend errors ([#1769](https://github.com/theexperiencecompany/gaia/issues/1769)) ([343526b](https://github.com/theexperiencecompany/gaia/commit/343526b99a9342273a40d9203d0ff0371bf1f64e))
* **waits:** answer in the chat as soon as a requested connect finishes ([#2098](https://github.com/theexperiencecompany/gaia/issues/2098)) ([eb041dc](https://github.com/theexperiencecompany/gaia/commit/eb041dc46eaa81fa82a46575ea5b8c3d0d8d41a3))
* **web:** rebuild public pages the moment a published integration or workflow changes ([#1937](https://github.com/theexperiencecompany/gaia/issues/1937)) ([0d88b89](https://github.com/theexperiencecompany/gaia/commit/0d88b89feec14b2c66a9321da614ce353e004dc4))
* **web:** unpaid accounts never touch the paid app shell ([#1585](https://github.com/theexperiencecompany/gaia/issues/1585)) ([34c1b73](https://github.com/theexperiencecompany/gaia/commit/34c1b73e6371f519d164a719f9d5892c628d5c87))
* workflow card on playbook replays, handled tool errors out of Sentry, Composio MCP server overrides, one bad Composio tool no longer breaks its toolkit ([#2082](https://github.com/theexperiencecompany/gaia/issues/2082)) ([1674234](https://github.com/theexperiencecompany/gaia/commit/1674234f4968d3864e68e31896e9dc0913259589))
* **workflows:** arm a provisioned workflow once, and treat an already-armed occurrence as armed ([#2048](https://github.com/theexperiencecompany/gaia/issues/2048)) ([96b1101](https://github.com/theexperiencecompany/gaia/commit/96b11010fbd13671e5fd0aea6777da864cbcfc52))
* **workflows:** draft steps without reasoning, behind one retry layer ([#1604](https://github.com/theexperiencecompany/gaia/issues/1604)) ([890a6b8](https://github.com/theexperiencecompany/gaia/commit/890a6b86cbfae62b5e7c9d7b48f1f6496fd6aaa7))
* **workflows:** resolve the Gmail fetch session from the replay's conversation_id ([#1494](https://github.com/theexperiencecompany/gaia/issues/1494)) ([ad0d919](https://github.com/theexperiencecompany/gaia/commit/ad0d919d730227b2862b8e0188a3dad64d8009b5))
* **workflows:** scheduled runs are counted, playbook times take seconds, and alert email is opt-in ([#1930](https://github.com/theexperiencecompany/gaia/issues/1930)) ([c37b4e1](https://github.com/theexperiencecompany/gaia/commit/c37b4e1b7edcce655e934b961316f99617efa6d9))


### Performance Improvements

* **api:** a tracked todo run recalls memories on its title, not its 8-20k-char brief ([#1983](https://github.com/theexperiencecompany/gaia/issues/1983)) ([b52c6a6](https://github.com/theexperiencecompany/gaia/commit/b52c6a6acda93d6140d12b717e4afdab4e5af337))
* **api:** an events stream open reads only the log window it sends, and a resume after a reaction sends only the amended item ([#1993](https://github.com/theexperiencecompany/gaia/issues/1993)) ([09d6b46](https://github.com/theexperiencecompany/gaia/commit/09d6b466263e2c0d729f9fe735498271a851d01f))
* **api:** faster, measured chat turns — memory lane fix, cached WorkOS keys, per-step timing ([#1840](https://github.com/theexperiencecompany/gaia/issues/1840)) ([ead06e0](https://github.com/theexperiencecompany/gaia/commit/ead06e0517228c141ca941ab60fe8981fad9c927))
* **api:** move VFS marker IO and journal dedupe off the event loop ([#1859](https://github.com/theexperiencecompany/gaia/issues/1859)) ([65747bb](https://github.com/theexperiencecompany/gaia/commit/65747bbe0763dcaabc94deb2cff315d4c6aec18d))
* **ci:** deploy the commit the merge queue tested, and start 12 jobs per PR push instead of 18 ([#1863](https://github.com/theexperiencecompany/gaia/issues/1863)) ([04d040b](https://github.com/theexperiencecompany/gaia/commit/04d040b869f8365d78f66af2fb811ad345151342))
* **ci:** mutation skips scripts, migrations, prompt text and constants-only modules ([#1903](https://github.com/theexperiencecompany/gaia/issues/1903)) ([98cd5b8](https://github.com/theexperiencecompany/gaia/commit/98cd5b836f0e67b32a4d6e571836428a15e3d7c1))
* **conversation:** the events stream sends each card once, changes as patches, and resumes after a head ([#1945](https://github.com/theexperiencecompany/gaia/issues/1945)) ([d85016a](https://github.com/theexperiencecompany/gaia/commit/d85016a7deaa23ad70eaca7276a02398d03d0dff))
* cut our latency around the comms model call on web and bots ([#1831](https://github.com/theexperiencecompany/gaia/issues/1831)) ([837d31b](https://github.com/theexperiencecompany/gaia/commit/837d31b994c23dc5c3566ac906f88aa3b35e3e67))

## [0.25.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.24.0...api-v0.25.0) (2026-10-26)


### Features

* activation-mode executor, HIL approval ledger, native reactions ([#1252](https://github.com/theexperiencecompany/gaia/issues/1252)) ([e183f36](https://github.com/theexperiencecompany/gaia/commit/e183f365bf341d5b17df06e4d164ef4756da6cba))
* **agent:** per-user standing instructions with approval-gated agent saves, and a skill update path ([#1478](https://github.com/theexperiencecompany/gaia/issues/1478)) ([819d2e0](https://github.com/theexperiencecompany/gaia/commit/819d2e064556d34df4bc751213449ae0559ac006))
* **alerts:** post every undelivered bot message to Slack; send a template outside WhatsApp's 24h window ([#1466](https://github.com/theexperiencecompany/gaia/issues/1466)) ([3d79a26](https://github.com/theexperiencecompany/gaia/commit/3d79a2689929a8ecb9e7f55e51c3abd58f3d5a35))
* **analytics:** attribute every server event, make dedupe real, add user:active ([#1337](https://github.com/theexperiencecompany/gaia/issues/1337)) ([701ef79](https://github.com/theexperiencecompany/gaia/commit/701ef7992a961db4201ec68733f5c0ebad5124a4))
* **analytics:** attribute LLM spend to feature, surface and workflow ([#1194](https://github.com/theexperiencecompany/gaia/issues/1194)) ([a60de06](https://github.com/theexperiencecompany/gaia/commit/a60de060f4e293aa1b9afe214b9f2b4b0b583ed2))
* **analytics:** live e2e against a test project, Mongo reconciliation, and history backfills ([#1340](https://github.com/theexperiencecompany/gaia/issues/1340)) ([993dbd4](https://github.com/theexperiencecompany/gaia/commit/993dbd47f98a9741951c088f3d3e8fe89771756f))
* **analytics:** one typed event catalog behind every PostHog capture ([#1334](https://github.com/theexperiencecompany/gaia/issues/1334)) ([22015dc](https://github.com/theexperiencecompany/gaia/commit/22015dc67ad68ed43fc6be5803a46d9e9888e002))
* **api:** benchmark end-to-end chat turn latency ([#1229](https://github.com/theexperiencecompany/gaia/issues/1229)) ([dd8637b](https://github.com/theexperiencecompany/gaia/commit/dd8637b6ace24760873cd11177cd95b922bb8a13))
* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* **api:** paid-only entitlement gate, server side ([#1241](https://github.com/theexperiencecompany/gaia/issues/1241)) ([dea3d78](https://github.com/theexperiencecompany/gaia/commit/dea3d788ef3332c39841a29e4dc7f59eb7f3e67b))
* bring back the non-browser work cut from [#876](https://github.com/theexperiencecompany/gaia/issues/876) ([#1296](https://github.com/theexperiencecompany/gaia/issues/1296)) ([3c63e24](https://github.com/theexperiencecompany/gaia/commit/3c63e24e33fa93d102a3fc24b3f3c9d01a5dba71))
* **browser:** agentic web browsing with Jev and Browser-Use, Chrome by default and Obscura opt-in ([#876](https://github.com/theexperiencecompany/gaia/issues/876)) ([97d85d3](https://github.com/theexperiencecompany/gaia/commit/97d85d326c2732a629a65852781512d9baa0c106))
* Claude Code and OpenCode runs in the sandbox that wake their todo ([#1316](https://github.com/theexperiencecompany/gaia/issues/1316)) ([2e8f3bd](https://github.com/theexperiencecompany/gaia/commit/2e8f3bd77d8a78f141b0dd949d76c42ee892d586))
* **comms:** a texting voice with reactions, silence and working OpenUI, on gpt-5.6-luna ([#1279](https://github.com/theexperiencecompany/gaia/issues/1279)) ([8fcba16](https://github.com/theexperiencecompany/gaia/commit/8fcba1684b31dc696d42432e63bdb68cb9122e0d))
* **comms:** write the silence and reaction directives as tags ([#1274](https://github.com/theexperiencecompany/gaia/issues/1274)) ([c45349b](https://github.com/theexperiencecompany/gaia/commit/c45349baf5e0b700d9f1bbdc3457349bc5474815))
* **deploy:** /health serves the commit, the deploy proves prod runs it, and alerts reach Slack too ([#1374](https://github.com/theexperiencecompany/gaia/issues/1374)) ([017c857](https://github.com/theexperiencecompany/gaia/commit/017c857820e8e59567653def12265508708a9a7a))
* **email:** inbox desk, thread todos, standing rules and sub-todos (combined stack) ([#1341](https://github.com/theexperiencecompany/gaia/issues/1341)) ([16c9682](https://github.com/theexperiencecompany/gaia/commit/16c9682af1909f510e2cb36f76e96452b66d5776))
* **execute:** compact tool docs with return shapes; hooked Composio tools keep the envelope ([#1278](https://github.com/theexperiencecompany/gaia/issues/1278)) ([6f45902](https://github.com/theexperiencecompany/gaia/commit/6f459022f4a5746e264a7d55b7ff83630da61b9f))
* **hil:** classify bot users' approval replies with JEV ([#1267](https://github.com/theexperiencecompany/gaia/issues/1267)) ([50df55d](https://github.com/theexperiencecompany/gaia/commit/50df55d3df51b1cc73489f39675b50932f31864b))
* **hil:** classify supported GitHub and Slack tools ([#1346](https://github.com/theexperiencecompany/gaia/issues/1346)) ([3e8c3eb](https://github.com/theexperiencecompany/gaia/commit/3e8c3eb36be0a5ea06f5d086b65a0adbef19c269))
* **integrations:** add Cal.com, Calendly, Outlook, Jira, Dropbox; quiet expected MCP OAuth + boundary Sentry noise ([#1313](https://github.com/theexperiencecompany/gaia/issues/1313)) ([4e454ab](https://github.com/theexperiencecompany/gaia/commit/4e454ab812401d6475a6320a28183e69e9b79ad2))
* **integrations:** connect several accounts per Composio integration ([#1315](https://github.com/theexperiencecompany/gaia/issues/1315)) ([3726cec](https://github.com/theexperiencecompany/gaia/commit/3726cec408bd91ae9a523a2b52311fb415b5da8f))
* **marketplace:** tool-grounded content for every published integration ([#1422](https://github.com/theexperiencecompany/gaia/issues/1422)) ([0c74f19](https://github.com/theexperiencecompany/gaia/commit/0c74f19a9d590100237a061f2ed38094a27c648e))
* **onboarding:** first-steps activation checklist, derived from real signals ([#1202](https://github.com/theexperiencecompany/gaia/issues/1202)) ([ac5741a](https://github.com/theexperiencecompany/gaia/commit/ac5741a2f7ec90e1cb3a27fe31de206a5821d01c))
* **pricing:** quote GAIA's price and discount code from the catalogue and server settings ([#1342](https://github.com/theexperiencecompany/gaia/issues/1342)) ([26424cb](https://github.com/theexperiencecompany/gaia/commit/26424cbe6f64ee46542e454278a118c5620fde61))
* **selfhost:** one-command self-hosting with a single AI key ([#1361](https://github.com/theexperiencecompany/gaia/issues/1361)) ([ef01b95](https://github.com/theexperiencecompany/gaia/commit/ef01b95063edeb9f4534557cfe8d893e704c7a79))
* **seo:** pages answer the queries ChatGPT and Gemini actually search ([#1524](https://github.com/theexperiencecompany/gaia/issues/1524)) ([fa12d1e](https://github.com/theexperiencecompany/gaia/commit/fa12d1eea7ac1831120d81ac0b621f83f71496c6))
* **todos:** activity.md is the todo's timeline, and canvas.md keeps its shape ([#1275](https://github.com/theexperiencecompany/gaia/issues/1275)) ([e0c90a0](https://github.com/theexperiencecompany/gaia/commit/e0c90a0d98e8d8f986799b1c76da749532214fa5))
* **todos:** deliver a tracked todo's run result to the user's chat app ([#1250](https://github.com/theexperiencecompany/gaia/issues/1250)) ([ce61978](https://github.com/theexperiencecompany/gaia/commit/ce6197811130d43bab9d6cc9991f32c212adfd3c))
* **todos:** tracked todos always run on the agent; HIL ledger and code mode on by default ([#1269](https://github.com/theexperiencecompany/gaia/issues/1269)) ([08688d9](https://github.com/theexperiencecompany/gaia/commit/08688d9491f44aee0e4ef934955d54dd88cf8359))
* **web:** receipt-printer celebration for post-payment success ([#1079](https://github.com/theexperiencecompany/gaia/issues/1079)) ([3ccb4df](https://github.com/theexperiencecompany/gaia/commit/3ccb4df36cb9f4abe253e7205ecb05636208f183))


### Bug Fixes

* **agent:** one source for the user's turn, one owner for run lifecycle analytics ([#1317](https://github.com/theexperiencecompany/gaia/issues/1317)) ([788d675](https://github.com/theexperiencecompany/gaia/commit/788d675a1b1593ca4eb6d08c196444fc063ef564))
* **agents:** an unresolvable connected integration no longer breaks the reply ([#1353](https://github.com/theexperiencecompany/gaia/issues/1353)) ([009e592](https://github.com/theexperiencecompany/gaia/commit/009e59281ceedb384053f91375ca845d45cb552d))
* **agents:** comms knows whether its executor is really running ([#1442](https://github.com/theexperiencecompany/gaia/issues/1442)) ([690dbf7](https://github.com/theexperiencecompany/gaia/commit/690dbf7709971a9a96fb8e4155558806a5734b31))
* **agents:** stop a task's subagents with it, and keep MCP tools GAIA's names shadow reachable ([#1270](https://github.com/theexperiencecompany/gaia/issues/1270)) ([6c9a104](https://github.com/theexperiencecompany/gaia/commit/6c9a104a34ea186503916600beed7ee693c77cbc))
* **analytics:** count real failures and opens, and carry turn, decision and paid-state properties ([#1339](https://github.com/theexperiencecompany/gaia/issues/1339)) ([d512320](https://github.com/theexperiencecompany/gaia/commit/d51232044c37e200f07b599451ae786f3310559c))
* **analytics:** one PostHog identity per person and no silent analytics outages ([#1319](https://github.com/theexperiencecompany/gaia/issues/1319)) ([152f790](https://github.com/theexperiencecompany/gaia/commit/152f7902a0f0d54ed457497ca3a00661589e146e))
* **analytics:** reconcile against the truth each PostHog event actually counts ([#1351](https://github.com/theexperiencecompany/gaia/issues/1351)) ([d14dfb6](https://github.com/theexperiencecompany/gaia/commit/d14dfb696928057ff4dfaca411d62992038c5d94))
* **analytics:** revenue events carry pre-tax local and USD amounts, renewals included ([#1332](https://github.com/theexperiencecompany/gaia/issues/1332)) ([58715a3](https://github.com/theexperiencecompany/gaia/commit/58715a3620adf5d23c09379e301988b5339d6dc6))
* **api:** evict per-loop Chroma state for closed event loops ([#1243](https://github.com/theexperiencecompany/gaia/issues/1243)) ([c159f03](https://github.com/theexperiencecompany/gaia/commit/c159f03e7c575251badb113106c8e086ac3228df))
* **api:** no agent runs as, and no record is owned by, a non-user ([#1320](https://github.com/theexperiencecompany/gaia/issues/1320)) ([b82d723](https://github.com/theexperiencecompany/gaia/commit/b82d723db4114ea4fcd16eb31ea4c2cfb070d9f5))
* **api:** reject a missing or foreign conversation with 404 on chat, upload and sessions ([#1359](https://github.com/theexperiencecompany/gaia/issues/1359)) ([4a54c79](https://github.com/theexperiencecompany/gaia/commit/4a54c794946c3116e1b0ef643e8ead099ffc97fd))
* **api:** summaries record only finished work; vision calls bill to the right user ([#1437](https://github.com/theexperiencecompany/gaia/issues/1437)) ([892e951](https://github.com/theexperiencecompany/gaia/commit/892e95155f4b4e70937b62ba08e4c99c4950c68b))
* bot connect links survive link previews; comms resumes unblocked work and acks with reactions ([#1307](https://github.com/theexperiencecompany/gaia/issues/1307)) ([69ed85d](https://github.com/theexperiencecompany/gaia/commit/69ed85dd753da48e96bee55b75e26ee1ae10f4ff))
* **bot:** unbrick chats holding an oversized reply ([#1481](https://github.com/theexperiencecompany/gaia/issues/1481)) ([0e62d16](https://github.com/theexperiencecompany/gaia/commit/0e62d16a139a3844d176e4f355a2208d73bdbf96))
* **bot:** unbrick chats holding an oversized reply; save replies as shown ([0e62d16](https://github.com/theexperiencecompany/gaia/commit/0e62d16a139a3844d176e4f355a2208d73bdbf96))
* **chat:** a card that fails to render no longer blanks the conversation ([#1365](https://github.com/theexperiencecompany/gaia/issues/1365)) ([1c8980a](https://github.com/theexperiencecompany/gaia/commit/1c8980a14bf03cc5ece9b0c2f40780f72d34a1b4))
* **chat:** a retried model call shows its reply once, and a failed turn sends one error frame ([#1373](https://github.com/theexperiencecompany/gaia/issues/1373)) ([4f3fe92](https://github.com/theexperiencecompany/gaia/commit/4f3fe92ee79b06e2f25f09b93b925c3a6942798c))
* **chat:** a single dollar sign is currency, not math ([#1277](https://github.com/theexperiencecompany/gaia/issues/1277)) ([6d8270d](https://github.com/theexperiencecompany/gaia/commit/6d8270d46b5ef4272851d69649cae870b7e08375))
* **chat:** accept a turn that carries only uploaded files ([#1326](https://github.com/theexperiencecompany/gaia/issues/1326)) ([550bb13](https://github.com/theexperiencecompany/gaia/commit/550bb13dd46b5bceb030ed247ddcdc9272846202))
* **chat:** never lose a turn's messages after its work committed; idempotent reminders ([#1360](https://github.com/theexperiencecompany/gaia/issues/1360)) ([8368008](https://github.com/theexperiencecompany/gaia/commit/8368008b3e1dcf3660fcb71ef6e6ee42c14f0687))
* **ci:** bump uv to 0.12.23 and simple-git to the patched major ([#1482](https://github.com/theexperiencecompany/gaia/issues/1482)) ([efc50b0](https://github.com/theexperiencecompany/gaia/commit/efc50b0b848760d1d1755d4c476bac8ce6f99d08))
* **ci:** clear the gitleaks false positives the [#1361](https://github.com/theexperiencecompany/gaia/issues/1361) squash commit tripped on master ([#1517](https://github.com/theexperiencecompany/gaia/issues/1517)) ([2ae5903](https://github.com/theexperiencecompany/gaia/commit/2ae5903e48927f57de291a5b5cfffa3f603a0e5e))
* **ci:** make local gates match CI so lint stops failing on the runner ([#1308](https://github.com/theexperiencecompany/gaia/issues/1308)) ([3bf2898](https://github.com/theexperiencecompany/gaia/commit/3bf2898a65de1577e29a983d21ac2aaf628f88e8))
* **ci:** tell mutation runs where the repo is, so analytics_ops tests can load scripts/ci/analytics.py ([#1392](https://github.com/theexperiencecompany/gaia/issues/1392)) ([8bada9d](https://github.com/theexperiencecompany/gaia/commit/8bada9dcf39dba6f6098c2063b3e4a5981fcc3d8))
* clear SonarCloud quality-gate bugs, vulnerabilities and hotspots ([#1266](https://github.com/theexperiencecompany/gaia/issues/1266)) ([318ec5e](https://github.com/theexperiencecompany/gaia/commit/318ec5ea6c1334a2bb333a459707be4a8080136e))
* **comms:** channel-aware approval wording (GAIA-713) ([58ff86c](https://github.com/theexperiencecompany/gaia/commit/58ff86cf42caa118b2437c3bd5d524d2071b570d))
* **comms:** channel-aware approval wording (GAIA-713) ([#1457](https://github.com/theexperiencecompany/gaia/issues/1457)) ([08bdf9c](https://github.com/theexperiencecompany/gaia/commit/08bdf9c90d7a43df65f2acc4690670198bab46ab))
* **comms:** channel-aware approval wording (GAIA-713) [reopen] ([#1459](https://github.com/theexperiencecompany/gaia/issues/1459)) ([58ff86c](https://github.com/theexperiencecompany/gaia/commit/58ff86cf42caa118b2437c3bd5d524d2071b570d))
* **comms:** stop message breaks ratcheting in stored replies ([#1518](https://github.com/theexperiencecompany/gaia/issues/1518)) ([da03a2a](https://github.com/theexperiencecompany/gaia/commit/da03a2a17b7b8108e98873deb009112bbcd8c2a6))
* **deps:** patch body-parser and filelock advisories ([#1486](https://github.com/theexperiencecompany/gaia/issues/1486)) ([af7763d](https://github.com/theexperiencecompany/gaia/commit/af7763d5f805e4e38e006ac63152034e3a774393))
* **deps:** patch the npm and virtualenv advisories ([#1440](https://github.com/theexperiencecompany/gaia/issues/1440)) ([367db01](https://github.com/theexperiencecompany/gaia/commit/367db01778c02cdd0712fe33bb414f3479d3d29b))
* drop the removed insights memory doc, per-runner trivy DB, sub-todos test timeout, run-delivery loop budget ([#1358](https://github.com/theexperiencecompany/gaia/issues/1358)) ([6ada85e](https://github.com/theexperiencecompany/gaia/commit/6ada85ef975beb383f54edfebc0ef60b805e7330))
* **executor:** end the unconnected-integration retrieval loop ([#1289](https://github.com/theexperiencecompany/gaia/issues/1289)) ([2385e20](https://github.com/theexperiencecompany/gaia/commit/2385e2079a03f8d4e2ea6189ca66504a5d337eb9))
* **files:** attach uploads to the conversation so agents read the real file ([#1469](https://github.com/theexperiencecompany/gaia/issues/1469)) ([b9d46d0](https://github.com/theexperiencecompany/gaia/commit/b9d46d03c571d3f92474b11d41526dce5d30b9b7))
* **inbox-desk:** fetch the Primary inbox, not category:primary ([#1493](https://github.com/theexperiencecompany/gaia/issues/1493)) ([4304265](https://github.com/theexperiencecompany/gaia/commit/43042658923732ccfd7bce01b869ae9c8d7e4174))
* **integrations:** batch MCP credential checks, read-only status overlay ([#1306](https://github.com/theexperiencecompany/gaia/issues/1306)) ([4e254e4](https://github.com/theexperiencecompany/gaia/commit/4e254e423924a1088b34f6c2c731118818601d7c))
* **lint:** split wrap_tool_invocation to drop PLR0915 below 50 statements ([#1404](https://github.com/theexperiencecompany/gaia/issues/1404)) ([01a86a2](https://github.com/theexperiencecompany/gaia/commit/01a86a22d978e3b41b76f8e73464e88a795d1429))
* **llm-cost:** make the llm_calls ledger the single source of LLM cost in PostHog ([#1323](https://github.com/theexperiencecompany/gaia/issues/1323)) ([c7196d2](https://github.com/theexperiencecompany/gaia/commit/c7196d29e48c8249f2f24e279f0a0f53debb05cc))
* **llm:** bind prompt_cache_key only onto a real OpenAI client ([#1322](https://github.com/theexperiencecompany/gaia/issues/1322)) ([3a2ffe6](https://github.com/theexperiencecompany/gaia/commit/3a2ffe6fa4e98faac3e48736b00ef0439fa6ee88))
* **logging:** a warning or error logged while handling an exception carries it ([#1375](https://github.com/theexperiencecompany/gaia/issues/1375)) ([ae11520](https://github.com/theexperiencecompany/gaia/commit/ae11520e10e2c2d3eed1e2c81c645094debd321e))
* **logging:** record the shape of user queries and messages, never their text ([#1324](https://github.com/theexperiencecompany/gaia/issues/1324)) ([1e25a66](https://github.com/theexperiencecompany/gaia/commit/1e25a667227e2e319e435d64207fac871b604764))
* **mcp:** a server tool's underscored arguments reach it under their own names ([#1272](https://github.com/theexperiencecompany/gaia/issues/1272)) ([be2df72](https://github.com/theexperiencecompany/gaia/commit/be2df72e26f3fb1c1249d4e5982af22cdb939a72))
* **oauth:** stop signup blocking on outbound email, and send both in parallel ([#1175](https://github.com/theexperiencecompany/gaia/issues/1175)) ([e32aa7e](https://github.com/theexperiencecompany/gaia/commit/e32aa7ee32c165738360d70740301192ec4d3c7f))
* **obscura:** pass Cloudflare's frame checks so npmjs.com renders again ([#1418](https://github.com/theexperiencecompany/gaia/issues/1418)) ([afc5178](https://github.com/theexperiencecompany/gaia/commit/afc51787f53021b429c3a150dad271bf87d4c3db))
* **schedules:** one recurring-schedule rule, and blocked jobs pause instead of re-arming ([#1318](https://github.com/theexperiencecompany/gaia/issues/1318)) ([d74df65](https://github.com/theexperiencecompany/gaia/commit/d74df65db670e2ece174054c0c669034e314f2e9))
* **security:** fail closed when a tool-call middleware raises before the tool runs ([#1338](https://github.com/theexperiencecompany/gaia/issues/1338)) ([e4ed606](https://github.com/theexperiencecompany/gaia/commit/e4ed606f3cb2f7d02bf20d1b9cf49cd1fc9e644f))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))
* **seo:** the site states GAIA's real pricing and licence in every locale ([#1436](https://github.com/theexperiencecompany/gaia/issues/1436)) ([f1ed54c](https://github.com/theexperiencecompany/gaia/commit/f1ed54cf7545c038e309bb3a5f38325958060812))
* stop Sentry noise, report worker crashes, keep memory batches, fix sandbox stream writes, budget-driven loop alert ([#1352](https://github.com/theexperiencecompany/gaia/issues/1352)) ([99a3023](https://github.com/theexperiencecompany/gaia/commit/99a30238911dbefbc1bb6bfdbab4c1c7ddd75066))
* **tests:** boot the contract-fuzz server on the lane's own Redis DB ([d66166d](https://github.com/theexperiencecompany/gaia/commit/d66166d628b667c9e92aa070b204cd0894db57d5))
* **tests:** pin only the tool executor's clock, not every perf_counter caller ([#1364](https://github.com/theexperiencecompany/gaia/issues/1364)) ([2f891e4](https://github.com/theexperiencecompany/gaia/commit/2f891e49675655fdefa0f8c4cccda03957fdd31d))
* **tests:** run the contract-fuzz server on the lane's own Redis DB ([#1508](https://github.com/theexperiencecompany/gaia/issues/1508)) ([d66166d](https://github.com/theexperiencecompany/gaia/commit/d66166d628b667c9e92aa070b204cd0894db57d5))
* **tests:** wait on events, not clocks — remove the timeout flakes that eject PRs from the merge queue ([#1504](https://github.com/theexperiencecompany/gaia/issues/1504)) ([402b7cd](https://github.com/theexperiencecompany/gaia/commit/402b7cd8929eb9389124ea367ab965247b40badf))
* **todos:** append watches atomically so concurrent connects never return "Try again" ([#1490](https://github.com/theexperiencecompany/gaia/issues/1490)) ([1155183](https://github.com/theexperiencecompany/gaia/commit/1155183bffbb0c345d66c280e1131b6a1e0e8552))
* **todos:** run tracked todos on the executor and deliver the result once ([#1273](https://github.com/theexperiencecompany/gaia/issues/1273)) ([7d1249c](https://github.com/theexperiencecompany/gaia/commit/7d1249cc0be74629f4607c4bab6850fed88e1fde))
* **todos:** slow list page and blank first load; auto-complete tracked todos when resolved ([#1303](https://github.com/theexperiencecompany/gaia/issues/1303)) ([d5e66ef](https://github.com/theexperiencecompany/gaia/commit/d5e66efb0ffbb52907d8b3335cd380515b5dfcf3))
* **triggers:** let tracked todos watch per-resource triggers, with scope validation ([#1249](https://github.com/theexperiencecompany/gaia/issues/1249)) ([7c76f1b](https://github.com/theexperiencecompany/gaia/commit/7c76f1bbb23ae23b9589a41ca3a33d9018126bcc))


### Performance Improvements

* **api:** cache the mid-tier context reads that gate chat TTFT ([#1240](https://github.com/theexperiencecompany/gaia/issues/1240)) ([7c0f7ae](https://github.com/theexperiencecompany/gaia/commit/7c0f7ae8436242d3e94794912f73921227e456e1))
* **memory:** fail-fast interactive recall to the embedding sidecar ([#1239](https://github.com/theexperiencecompany/gaia/issues/1239)) ([1360d7d](https://github.com/theexperiencecompany/gaia/commit/1360d7d7bac05f6934ded01f1734961ffc523940))
* **memory:** trim rerank pool to 16, fetch recall entries in one round ([#1245](https://github.com/theexperiencecompany/gaia/issues/1245)) ([bbc9bf3](https://github.com/theexperiencecompany/gaia/commit/bbc9bf3ef9737df056c90aa35f032645eecf5107))


### Documentation

* compress every docstring and comment to its contract ([#1223](https://github.com/theexperiencecompany/gaia/issues/1223)) ([c0ad39a](https://github.com/theexperiencecompany/gaia/commit/c0ad39a815ca8ab80a4e3f3c565b1c9e4f66eec2))

## [0.24.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.23.0...api-v0.24.0) (2026-09-14)


### Features

* server owns every mutating analytics event, drop frontend duplicates ([#1227](https://github.com/theexperiencecompany/gaia/issues/1227)) ([676a1a4](https://github.com/theexperiencecompany/gaia/commit/676a1a4647dfcf5cec9adbaba3436f2229d017b9))


### Bug Fixes

* **desktop:** repair splash, window lifecycle and next-server prepare ([#1222](https://github.com/theexperiencecompany/gaia/issues/1222)) ([b677ec0](https://github.com/theexperiencecompany/gaia/commit/b677ec05af08f5f246ebff7d233e6a1eeec70afe))

## [0.23.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.22.0...api-v0.23.0) (2026-09-13)


### Features

* **api,web:** Google Drive connector + attach files to Gmail drafts ([#1185](https://github.com/theexperiencecompany/gaia/issues/1185)) ([cdd1bde](https://github.com/theexperiencecompany/gaia/commit/cdd1bdeeff098850e8e1807432d8a73428bc7ddc))
* **api,web:** tracked-todo notes are files the executor edits directly ([#1215](https://github.com/theexperiencecompany/gaia/issues/1215)) ([a4984f7](https://github.com/theexperiencecompany/gaia/commit/a4984f787a5bcf6c53c344a45f0544f8272fe57e))
* **api:** add updatedAt index on conversations collection ([#1138](https://github.com/theexperiencecompany/gaia/issues/1138)) ([fdf432d](https://github.com/theexperiencecompany/gaia/commit/fdf432d5a9a5f231029e957acedadf02d84886fa))
* **api:** expose reminder tools directly, deliver reminders/todos back into their chat ([#1177](https://github.com/theexperiencecompany/gaia/issues/1177)) ([168d3e5](https://github.com/theexperiencecompany/gaia/commit/168d3e572e4619d6abad886d46d1b96fddbb972f))
* **api:** let the comms agent search the web and fetch pages itself ([#1207](https://github.com/theexperiencecompany/gaia/issues/1207)) ([1265832](https://github.com/theexperiencecompany/gaia/commit/1265832c8e9ed2b5d723c4512ad15a594895e09d))
* **api:** llm_calls ledger — one queryable document per model call ([#1157](https://github.com/theexperiencecompany/gaia/issues/1157)) ([792bbb2](https://github.com/theexperiencecompany/gaia/commit/792bbb298cd1fa92e310e35ca47e6b847eb646eb))
* **ci:** run CI on the home server with GitHub fallback; move sensitive infra to a private repo ([#1131](https://github.com/theexperiencecompany/gaia/issues/1131)) ([f38a9e6](https://github.com/theexperiencecompany/gaia/commit/f38a9e6c06b3f5e1cd6555c4bea82531f5d2ddca))
* expose custom and device-hosted MCP servers to the agent from chat ([#1208](https://github.com/theexperiencecompany/gaia/issues/1208)) ([9e97335](https://github.com/theexperiencecompany/gaia/commit/9e973359c2da0ec143f23d35daefd65fbb6aa334))
* **playbooks:** typed steps, for_each, decline kinds, a lifecycle state machine, and the drive that tests them ([#1199](https://github.com/theexperiencecompany/gaia/issues/1199)) ([967cb23](https://github.com/theexperiencecompany/gaia/commit/967cb23c4e86aee523480e9a59a62c811028d8c1))
* **triggers:** tracked todos that watch external events and wake themselves ([#1176](https://github.com/theexperiencecompany/gaia/issues/1176)) ([28ca57b](https://github.com/theexperiencecompany/gaia/commit/28ca57bbf416ec05be6ad857b8ea9142f59b6950))
* **workflows:** author playbooks as inline $ask slots, checked against the run that writes them ([#1187](https://github.com/theexperiencecompany/gaia/issues/1187)) ([21720c7](https://github.com/theexperiencecompany/gaia/commit/21720c72a07b89d595e7e5928a0e01814ab32370))
* **workflows:** replay a workflow settled tool calls from a playbook ([#1129](https://github.com/theexperiencecompany/gaia/issues/1129)) ([ec8fc69](https://github.com/theexperiencecompany/gaia/commit/ec8fc6914728448f89e538a52590b585721a08a0))


### Bug Fixes

* **agents:** stop rejecting handoffs whose task text names another integration ([#1206](https://github.com/theexperiencecompany/gaia/issues/1206)) ([d22b1ea](https://github.com/theexperiencecompany/gaia/commit/d22b1eaf473f48b8b7bab01188042d5f4d0c49a4))
* **api,infra:** make the backend correct and safe under multiple replicas ([#1141](https://github.com/theexperiencecompany/gaia/issues/1141)) ([5e5961b](https://github.com/theexperiencecompany/gaia/commit/5e5961b6b1993328d3eaecc5718dbdc5b7916a25))
* **api:** attribute every OpenRouter client, with a distinct dev identity ([#1120](https://github.com/theexperiencecompany/gaia/issues/1120)) ([e10b4c6](https://github.com/theexperiencecompany/gaia/commit/e10b4c6804a6331aeca23c2b83bd11c073b90633))
* **api:** book what OpenRouter charged, not what the price table guesses ([#1137](https://github.com/theexperiencecompany/gaia/issues/1137)) ([a9a5f7a](https://github.com/theexperiencecompany/gaia/commit/a9a5f7a92c2cedbdcc0425340b1243bb073b90f7))
* **api:** carry the workflow execution id into the executor's boundary ([#1180](https://github.com/theexperiencecompany/gaia/issues/1180)) ([dab3fa4](https://github.com/theexperiencecompany/gaia/commit/dab3fa4b5c066e208808b549b6f56169eadfc68c))
* **api:** keep OpenRouter's real provider name on the response ([#1159](https://github.com/theexperiencecompany/gaia/issues/1159)) ([291e7d9](https://github.com/theexperiencecompany/gaia/commit/291e7d916381420d116385087614e5a8d29c49fc))
* **api:** record fired reminders in the conversation's langgraph thread ([#1172](https://github.com/theexperiencecompany/gaia/issues/1172)) ([d25ad05](https://github.com/theexperiencecompany/gaia/commit/d25ad0580cbb461ca4bbcc979e523d1571f479a4))
* **api:** repair Google Calendar fetch — server-loop dispatch and null calendar_ids ([#1200](https://github.com/theexperiencecompany/gaia/issues/1200)) ([76c1af3](https://github.com/theexperiencecompany/gaia/commit/76c1af30a2f85efee6736ff2852e03d40cd9d988))
* **api:** serialize pg checkpointer migration across xdist workers ([#1173](https://github.com/theexperiencecompany/gaia/issues/1173)) ([96ef0a2](https://github.com/theexperiencecompany/gaia/commit/96ef0a219490e970f4096f6a2cc8956b33415781))
* **api:** stop charging users' budgets for the sticky-flip answer we discard ([#1145](https://github.com/theexperiencecompany/gaia/issues/1145)) ([2f6e0f4](https://github.com/theexperiencecompany/gaia/commit/2f6e0f41e3afedf875fee38d21a6cf7d3c1bc668))
* **api:** type todo priority as the Priority enum so the tool schema closes the set ([#1190](https://github.com/theexperiencecompany/gaia/issues/1190)) ([7182bba](https://github.com/theexperiencecompany/gaia/commit/7182bba9a9aa3ec7c53290d202a9e0dd8691506b))
* **api:** workflow instructions carry the task, not the workflow's own config ([#1178](https://github.com/theexperiencecompany/gaia/issues/1178)) ([22b5134](https://github.com/theexperiencecompany/gaia/commit/22b5134636678ebebe9b1374d9d484da6dedc6c2))
* **bots:** one DM, one session, on every platform ([#1128](https://github.com/theexperiencecompany/gaia/issues/1128)) ([9ff3b3d](https://github.com/theexperiencecompany/gaia/commit/9ff3b3dc80b20676c184b68cb63ffbf4167a7541))
* **llm:** pin provider routing and delete the sticky-flip replay ([#1155](https://github.com/theexperiencecompany/gaia/issues/1155)) ([0494de6](https://github.com/theexperiencecompany/gaia/commit/0494de6410b3ca2c8ee4adbee2f041365036bcfb))
* **memory:** refuse a verified document that shrank more than it struck ([#1121](https://github.com/theexperiencecompany/gaia/issues/1121)) ([79f5fa1](https://github.com/theexperiencecompany/gaia/commit/79f5fa1c4afe65f386bbc9d2a73c1b451a5b6ffc))
* **web,api:** fix notifications page bugs — scrollbar, banner dismiss, tabs, flicker, mark-all-read ([#1212](https://github.com/theexperiencecompany/gaia/issues/1212)) ([3f96975](https://github.com/theexperiencecompany/gaia/commit/3f96975aafdb608d9e6dc16ea22c23550270801d))
* **worker:** bound the health-check canvas and contain per-todo failures in the maintenance sweep ([#1191](https://github.com/theexperiencecompany/gaia/issues/1191)) ([e97e39b](https://github.com/theexperiencecompany/gaia/commit/e97e39be83267b33dfc18546aa3b09a42482abd6))
* **workflows:** escape the literal example in the signal-matching prompt ([#1189](https://github.com/theexperiencecompany/gaia/issues/1189)) ([c14ea4f](https://github.com/theexperiencecompany/gaia/commit/c14ea4f72be6207596ec5309386f3c46aa345564))


### Performance Improvements

* **memory:** skip empty-turn extraction, dedupe the journal, expire legacy agenda rows ([#1126](https://github.com/theexperiencecompany/gaia/issues/1126)) ([9328653](https://github.com/theexperiencecompany/gaia/commit/93286536ecaf07dfce73418727a44c3face0c76f))

## [0.22.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.21.0...api-v0.22.0) (2026-08-25)


### Features

* agent-first harness — deterministic e2e testing, direct agent invocation, and a leaner CI ([#877](https://github.com/theexperiencecompany/gaia/issues/877)) ([16d7e7e](https://github.com/theexperiencecompany/gaia/commit/16d7e7e494b54c1188d66024cae3df1b786e4423))
* **agents:** env-configurable custom dev LLM provider for cheap bulk testing ([#891](https://github.com/theexperiencecompany/gaia/issues/891)) ([fc937af](https://github.com/theexperiencecompany/gaia/commit/fc937af608c73148806de742e7ebe1f2f422b18f))
* **agents:** harness reliability, HIL approval fixes, tool discovery, and the permissions + usage UX around them ([#881](https://github.com/theexperiencecompany/gaia/issues/881)) ([dfe4de9](https://github.com/theexperiencecompany/gaia/commit/dfe4de9737952d0e32ea2e16f225f9ff5ef92a0e))
* **agents:** native image reading, persisted screenshots, URL download tool ([#874](https://github.com/theexperiencecompany/gaia/issues/874)) ([4e5a38e](https://github.com/theexperiencecompany/gaia/commit/4e5a38e420a3e8eb4de3b3bd7461d338a4b7a9f1))
* **analytics:** unify PostHog identity on stable user IDs and add core event capture ([#1007](https://github.com/theexperiencecompany/gaia/issues/1007)) ([45e843d](https://github.com/theexperiencecompany/gaia/commit/45e843d4bb7519a3849a7b1491395b1ba9cc4665))
* **api:** add operational account-deletion script ([a7f4a13](https://github.com/theexperiencecompany/gaia/commit/a7f4a133e74fa604a5f219a4a619a58a920883db))
* **api:** development-only auth bypass for agent-driven testing ([#861](https://github.com/theexperiencecompany/gaia/issues/861)) ([a69603d](https://github.com/theexperiencecompany/gaia/commit/a69603d8b71867fa571b015302222637b4e3d9f0))
* **api:** nurture email sequence engine + lifecycle templates (GAIA-523) ([#873](https://github.com/theexperiencecompany/gaia/issues/873)) ([73dc591](https://github.com/theexperiencecompany/gaia/commit/73dc59184905aa5986c66d2a58b538c918f46c19))
* **api:** operational account-deletion script ([#1081](https://github.com/theexperiencecompany/gaia/issues/1081)) ([a7f4a13](https://github.com/theexperiencecompany/gaia/commit/a7f4a133e74fa604a5f219a4a619a58a920883db))
* **api:** provider-agnostic platform email service ([#862](https://github.com/theexperiencecompany/gaia/issues/862)) ([f2d7baa](https://github.com/theexperiencecompany/gaia/commit/f2d7baa87f6fc7524a0c6c55253f8c5a6c7018b6))
* **api:** support E2B_DOMAIN for the EU cluster migration ([#879](https://github.com/theexperiencecompany/gaia/issues/879)) ([acfff99](https://github.com/theexperiencecompany/gaia/commit/acfff995eb0e8a3bb0ab138f4110721c5968fe03))
* **api:** typed MongoDB repository layer for all 33 collections ([#880](https://github.com/theexperiencecompany/gaia/issues/880)) ([b57249a](https://github.com/theexperiencecompany/gaia/commit/b57249ac3bd563d83f95790edcf23d2a58d3a150))
* **billing:** Pro subscription tools, real checkout links, and the usage-wall fix that makes them deliverable ([#1074](https://github.com/theexperiencecompany/gaia/issues/1074)) ([7916035](https://github.com/theexperiencecompany/gaia/commit/7916035e2c92e3a5f5f5f08d5b489109a7dba32f))
* **bots:** iMessage platform via Photon/Spectrum with Pro gating ([#1016](https://github.com/theexperiencecompany/gaia/issues/1016)) ([8b054d9](https://github.com/theexperiencecompany/gaia/commit/8b054d999ca3791fc9bf141a581a0cbac1a1a4fd))
* **chat:** remove composer char limit, paste-to-attachment, direct file uploads ([#859](https://github.com/theexperiencecompany/gaia/issues/859)) ([9996471](https://github.com/theexperiencecompany/gaia/commit/9996471d1caaa50bceb06b8ad3db1e5121c8cd04))
* **cli:** ship gaia bridge inside the published CLI and rework the device pairing page ([#1069](https://github.com/theexperiencecompany/gaia/issues/1069)) ([1038371](https://github.com/theexperiencecompany/gaia/commit/103837155f128aa8033e078a12981cc66ab5690b))
* **dev:** flag-based dev auth bypass, real login by default ([#883](https://github.com/theexperiencecompany/gaia/issues/883)) ([2c70109](https://github.com/theexperiencecompany/gaia/commit/2c70109bdf5ea087c91a5cf57df2a15e34501170))
* **device-bridge:** secure local MCP + filesystem bridge for GAIA ([#857](https://github.com/theexperiencecompany/gaia/issues/857)) ([a1c8399](https://github.com/theexperiencecompany/gaia/commit/a1c839937c79c72863cc5a1bb34437d73b59c0a8))
* **devx:** ci:local, ci:remote, pr:comments — agent-legible shipping gates ([#1093](https://github.com/theexperiencecompany/gaia/issues/1093)) ([efd45e0](https://github.com/theexperiencecompany/gaia/commit/efd45e0960831e5e729703f6d891ddddda9679c4))
* Extract PDF/DOCX/XLSX/PPTX/CSV locally via anydoc + pdf-inspector ([#890](https://github.com/theexperiencecompany/gaia/issues/890)) ([e6c71c4](https://github.com/theexperiencecompany/gaia/commit/e6c71c4285347c134a5db6857cb46926033e97c6))
* free-tier usage caps + pro cost-based limits ([#855](https://github.com/theexperiencecompany/gaia/issues/855)) ([606b495](https://github.com/theexperiencecompany/gaia/commit/606b49520b735f00d6199673728a263f3ac48839))
* **gmail:** inbox summary tool, body normalization, and agent docs ([#783](https://github.com/theexperiencecompany/gaia/issues/783)) ([0edf4a4](https://github.com/theexperiencecompany/gaia/commit/0edf4a4e9e705e337d52cb6502c184da4d3d1144))
* **hil:** dynamic human-in-the-loop approvals for destructive tools ([#856](https://github.com/theexperiencecompany/gaia/issues/856)) ([f63540f](https://github.com/theexperiencecompany/gaia/commit/f63540fce41aae798e3ce681e6de3f26e5ece70e))
* **infra:** add JuiceFS metadata redis to dev stack ([#933](https://github.com/theexperiencecompany/gaia/issues/933)) ([f7cf4eb](https://github.com/theexperiencecompany/gaia/commit/f7cf4ebdce4086e87b497f671eaa63c7c4904fa9))
* **lints:** baseline-free suppression governance — every suppression carries its why ([#1066](https://github.com/theexperiencecompany/gaia/issues/1066)) ([ccd693e](https://github.com/theexperiencecompany/gaia/commit/ccd693e8e5af46e3a081327a1ce77eda62cf3193))
* **llm:** DeepSeek V4 Flash 0731 as the default model for every tier ([#910](https://github.com/theexperiencecompany/gaia/issues/910)) ([e6d4ffb](https://github.com/theexperiencecompany/gaia/commit/e6d4ffb0329d3c1c4fc82f83ce50cc3419283de5))
* **observability:** wide-event enforcement across all surfaces — evlog gates, Babel bots scanner, min-score rework, gate simplification ([#884](https://github.com/theexperiencecompany/gaia/issues/884)) ([5040dca](https://github.com/theexperiencecompany/gaia/commit/5040dca5373f11f28394d234469e4d1c3cd6fb45))
* **pricing:** show platform icons inline in plan features and gate iMessage to Pro ([#1059](https://github.com/theexperiencecompany/gaia/issues/1059)) ([2889599](https://github.com/theexperiencecompany/gaia/commit/28895999c7d50534f1d1049c7cd4ec80b9bae1a4))
* **pricing:** yearly plan gives 2 months free instead of 3 ([#921](https://github.com/theexperiencecompany/gaia/issues/921)) ([88c23ca](https://github.com/theexperiencecompany/gaia/commit/88c23ca876532b5cd3717d391f122c2ac4cd14dd))
* **web:** founder's letter with early-bird discount offer ([#1000](https://github.com/theexperiencecompany/gaia/issues/1000)) ([6968a48](https://github.com/theexperiencecompany/gaia/commit/6968a48bca47b390f8536ed03862af133bc6deeb))
* **web:** revamp the marketing site — homepage, footer, navbar, pricing, and demos ([#858](https://github.com/theexperiencecompany/gaia/issues/858)) ([ce8cc09](https://github.com/theexperiencecompany/gaia/commit/ce8cc09bbf2e9c56c5dca207a830bd93922ef602))
* **workflows:** explore workflows revamp — curated seed, custom icons, built-in cards ([#1001](https://github.com/theexperiencecompany/gaia/issues/1001)) ([2159fce](https://github.com/theexperiencecompany/gaia/commit/2159fcedbead6ae118e2771d0cf3bad7a15d0957))
* **workflows:** structured workflow-creator pipeline + integration discovery ([#852](https://github.com/theexperiencecompany/gaia/issues/852)) ([6a7d694](https://github.com/theexperiencecompany/gaia/commit/6a7d694fd453738fc3630f1350c21b0c8bfc8eae))
* **workflows:** workflow UX redesign and onboarding integration selection ([#833](https://github.com/theexperiencecompany/gaia/issues/833)) ([174b1a0](https://github.com/theexperiencecompany/gaia/commit/174b1a020a73f346c3eb27c0c3738214b646868d))


### Bug Fixes

* **agents:** root-cause fixes for Telegram reply quality, memory hygiene, executor grounding and bot sessions ([#1094](https://github.com/theexperiencecompany/gaia/issues/1094)) ([11995af](https://github.com/theexperiencecompany/gaia/commit/11995af04d752a6025d4c7d4ec998138ecaf0f95))
* **agents:** source the executor's verbatim request from the server, not the comms model ([#1085](https://github.com/theexperiencecompany/gaia/issues/1085)) ([f911fd7](https://github.com/theexperiencecompany/gaia/commit/f911fd7f68c758c93647df8d98f5d671d1b43bd8))
* **agents:** stop search_reminders_tool failing every call on datetime serialization ([#1062](https://github.com/theexperiencecompany/gaia/issues/1062)) ([31d3dc6](https://github.com/theexperiencecompany/gaia/commit/31d3dc6dfa56e879eb791106bff9732cb58d206c))
* **agents:** stop unregistered custom_llm from killing every agent graph ([c941fa1](https://github.com/theexperiencecompany/gaia/commit/c941fa1b0c38ce911452532cdf3e2b6ee455f5f6))
* **agents:** stop unregistered custom_llm from killing every agent graph ([#1004](https://github.com/theexperiencecompany/gaia/issues/1004)) ([68b6260](https://github.com/theexperiencecompany/gaia/commit/68b626016b0b3080717fc876420b687470ca30fc))
* **agents:** summarize provider-subagent history; stop clobbering the workflow log namespace ([f2d0972](https://github.com/theexperiencecompany/gaia/commit/f2d0972a44732274f3896aae5b023e3dcd0b078e))
* **agent:** stop checkpointed threads accumulating a prompt stack per run ([44e809f](https://github.com/theexperiencecompany/gaia/commit/44e809f960a542ed67108dc3a7619b8918abd1b8))
* **agent:** stop checkpointed threads accumulating a prompt stack per run ([#972](https://github.com/theexperiencecompany/gaia/issues/972)) ([fa2b2a9](https://github.com/theexperiencecompany/gaia/commit/fa2b2a9a409924e7afb9383dcb090c5587115310))
* **api,infra:** redis juicefs metadata + worker memory headroom ([c8bb7ef](https://github.com/theexperiencecompany/gaia/commit/c8bb7ef0501327c14a399beb32151bbe2c794605))
* **api,infra:** redis juicefs metadata + worker memory headroom ([#896](https://github.com/theexperiencecompany/gaia/issues/896)) ([e9d3095](https://github.com/theexperiencecompany/gaia/commit/e9d3095140b4fd134a54dd954210460ae9a7d1e6))
* **api,oauth:** downgrade missing WorkOS auth code log to warning ([48e3802](https://github.com/theexperiencecompany/gaia/commit/48e38025a561d654968d386907437f13cbd866ef))
* **api,oauth:** downgrade missing WorkOS auth code log to warning ([#905](https://github.com/theexperiencecompany/gaia/issues/905)) ([f5c32b7](https://github.com/theexperiencecompany/gaia/commit/f5c32b7e21ae3dd874f69b9b053cc83aefe53011))
* **api,sandbox:** prevent 404 when resuming evicted sandboxes ([5b1ac68](https://github.com/theexperiencecompany/gaia/commit/5b1ac6864103efc11937759a5984f658b9378fae))
* **api,sandbox:** prevent 404 when resuming evicted sandboxes ([#909](https://github.com/theexperiencecompany/gaia/issues/909)) ([bee6938](https://github.com/theexperiencecompany/gaia/commit/bee6938418c595a477b3b2114421d0a8b9337a7e))
* **api:** batch email trigger events instead of one agent run per message ([#1082](https://github.com/theexperiencecompany/gaia/issues/1082)) ([1cf2295](https://github.com/theexperiencecompany/gaia/commit/1cf2295de95ac0514028603c9a3b557fa1e58de7))
* **api:** compact tool outputs into an LLM digest, JuiceFS link optional ([#916](https://github.com/theexperiencecompany/gaia/issues/916)) ([#1065](https://github.com/theexperiencecompany/gaia/issues/1065)) ([7632723](https://github.com/theexperiencecompany/gaia/commit/7632723557a124b83928ce887a6288193a42b04b))
* **api:** drop removed ast aliases so config schema dump works on Python 3.12+ ([#878](https://github.com/theexperiencecompany/gaia/issues/878)) ([beebc92](https://github.com/theexperiencecompany/gaia/commit/beebc92c7b97487dcbc8ff5004932c43b3e45281))
* **api:** extract calendar_events_endpoint() to fix all 8 call sites, not just 2 ([e9bf9d7](https://github.com/theexperiencecompany/gaia/commit/e9bf9d7911db43c470c5e826a6c964e58685b2d6))
* **api:** gracefully handle Composio NotFoundError for unconnected accounts ([#932](https://github.com/theexperiencecompany/gaia/issues/932)) ([4fa33a4](https://github.com/theexperiencecompany/gaia/commit/4fa33a4b425e91291509ea1fc09a8ca4cfbf8493))
* **api:** log 404s from deleted conversations as info ([#906](https://github.com/theexperiencecompany/gaia/issues/906)) ([d70e3ca](https://github.com/theexperiencecompany/gaia/commit/d70e3ca7b37b314c84984c884e966651edc2ee5f))
* **api:** record platform-delivered results in the conversation's langgraph thread ([#1086](https://github.com/theexperiencecompany/gaia/issues/1086)) ([c9f7a3b](https://github.com/theexperiencecompany/gaia/commit/c9f7a3bc10c5ffdbd0321becd5d23ee963b8ece9))
* **api:** repair lint errors newer ruff flags on master ([a4054bd](https://github.com/theexperiencecompany/gaia/commit/a4054bd6d1eaeb0d305df97b0100a409a865c006))
* **api:** reset-to-default left system workflows running their old prompt ([#1090](https://github.com/theexperiencecompany/gaia/issues/1090)) ([d9537dd](https://github.com/theexperiencecompany/gaia/commit/d9537dd2986433fb48b30e1f0d69db1d55d10e78))
* **api:** stop leaking host-side /users/&lt;uid&gt; paths to the LLM ([#1097](https://github.com/theexperiencecompany/gaia/issues/1097)) ([acfe7af](https://github.com/theexperiencecompany/gaia/commit/acfe7af31cd2c6f27b08e7d60f39418e9b182b65))
* **api:** URL-encode calendar IDs in calendar service to prevent 404s ([5f2c23d](https://github.com/theexperiencecompany/gaia/commit/5f2c23d04c678f457218f34d217f5588913a4cfc))
* **api:** URL-encode calendar IDs in calendar service to prevent 404s ([#930](https://github.com/theexperiencecompany/gaia/issues/930)) ([c3ce106](https://github.com/theexperiencecompany/gaia/commit/c3ce106acf27e380cb5dcae084df93c6132a7f3f))
* **api:** URL-encode calendar/event IDs at the two sites [#930](https://github.com/theexperiencecompany/gaia/issues/930) missed ([de62812](https://github.com/theexperiencecompany/gaia/commit/de628128c3608ee3017afb5f64a065cc48f45a12))
* **api:** URL-encode calendar/event IDs at the two sites [#930](https://github.com/theexperiencecompany/gaia/issues/930) missed ([#969](https://github.com/theexperiencecompany/gaia/issues/969)) ([8d0d72d](https://github.com/theexperiencecompany/gaia/commit/8d0d72dbf3481983fa5042688cf0d3c8e4827d7d))
* **bots:** apply the daily cost wall to bot chat as well ([970b62f](https://github.com/theexperiencecompany/gaia/commit/970b62fca9e702743c05fc973321d58de05690bb))
* **bots:** keep the bot SSE socket alive through a proxy on long turns ([#1055](https://github.com/theexperiencecompany/gaia/issues/1055)) ([2d7ee43](https://github.com/theexperiencecompany/gaia/commit/2d7ee4396c09977c8e9ab071d41fdec78636bd45))
* **bots:** meter bot chat against the plan quota like web chat ([3b2f8a3](https://github.com/theexperiencecompany/gaia/commit/3b2f8a3cdb5e02292a8c15d1ab5282e6807fde52))
* **bots:** meter bot chat against the plan quota like web chat ([#996](https://github.com/theexperiencecompany/gaia/issues/996)) ([b648c6d](https://github.com/theexperiencecompany/gaia/commit/b648c6d7df569aa519189f75bc7668af8604e774))
* **chat:** always surface LLM failures in the UI, and stop compounding retries ([#1006](https://github.com/theexperiencecompany/gaia/issues/1006)) ([4f6ae96](https://github.com/theexperiencecompany/gaia/commit/4f6ae96f957c94adfb9c00fb160efa13ff01221c))
* **chromadb:** disable all telemetry to prevent capture() crash ([#1022](https://github.com/theexperiencecompany/gaia/issues/1022)) ([fc6e1a4](https://github.com/theexperiencecompany/gaia/commit/fc6e1a442fff39c83c462b54ff7e66168bbae391))
* **chroma:** limit concurrent _apply_put_ops to prevent ENFILE 24 ([#920](https://github.com/theexperiencecompany/gaia/issues/920)) ([b95ebdb](https://github.com/theexperiencecompany/gaia/commit/b95ebdb4fb2e1da0e27b9ca594ef78d9e8d54594))
* **chroma:** make the put-batch write semaphore process-wide, not per-call ([#1027](https://github.com/theexperiencecompany/gaia/issues/1027)) ([15740ef](https://github.com/theexperiencecompany/gaia/commit/15740efe92a33b5473583e59eaa862a46666f64e))
* **ci:** mutate each module against every test file that covers it, not one ([#1015](https://github.com/theexperiencecompany/gaia/issues/1015)) ([4c973f3](https://github.com/theexperiencecompany/gaia/commit/4c973f34491a6dfa42ca7f4cfc9f114438edfc19))
* **ci:** mutation gate skips comment-only diffs instead of demanding tests ([8ee2776](https://github.com/theexperiencecompany/gaia/commit/8ee2776e6aac05fd91441abb0e7f4cf47e0c9477))
* **imessage:** show the number to text instead of an Apple-only deep link ([#1046](https://github.com/theexperiencecompany/gaia/issues/1046)) ([5587baa](https://github.com/theexperiencecompany/gaia/commit/5587baabc36889f077fe17ccb14216f02352b01d))
* **limits:** background workflow runs no longer send 'you hit your limit' emails, and don't run before onboarding ([#1024](https://github.com/theexperiencecompany/gaia/issues/1024)) ([a5794c9](https://github.com/theexperiencecompany/gaia/commit/a5794c922e1737b9dd48593b877cf2d9c28d41fb))
* **logging:** make log.set merge a namespace instead of replacing it ([11e8009](https://github.com/theexperiencecompany/gaia/commit/11e8009b357eb519e18fb76cc3cb7c938c36a467))
* **logging:** make log.set merge a namespace instead of replacing it ([#995](https://github.com/theexperiencecompany/gaia/issues/995)) ([5630517](https://github.com/theexperiencecompany/gaia/commit/563051751cb321da348fdccbe1d51b58d98a3a41))
* **memory:** bound embedding sidecar batches — OOM-proof request path ([#918](https://github.com/theexperiencecompany/gaia/issues/918)) ([#1070](https://github.com/theexperiencecompany/gaia/issues/1070)) ([5de975a](https://github.com/theexperiencecompany/gaia/commit/5de975a301e3691b1ceecef7b609df10b070f56d))
* **memory:** let the repair script build the Postgres engine it needs ([#1100](https://github.com/theexperiencecompany/gaia/issues/1100)) ([a900d0f](https://github.com/theexperiencecompany/gaia/commit/a900d0ff22c1c9651b61c447e67130bfcd02bbbf))
* **memory:** retire a memory's parent only when its child restates it ([#1101](https://github.com/theexperiencecompany/gaia/issues/1101)) ([75099e4](https://github.com/theexperiencecompany/gaia/commit/75099e43a87218c6b46854bab9aff4620a550ba1))
* **notifications:** honour limit, drop phantom routes, unify the two hooks ([#934](https://github.com/theexperiencecompany/gaia/issues/934)) ([c7f5915](https://github.com/theexperiencecompany/gaia/commit/c7f5915225c759e5f5c959f4356015640fd90aa2))
* **oauth:** Downgrade invalid OAuth state token log to warning ([71b4c5e](https://github.com/theexperiencecompany/gaia/commit/71b4c5e5870fb4c4ac0b39981de7a1e17ee7cfd3))
* **oauth:** Downgrade invalid OAuth state token log to warning ([#919](https://github.com/theexperiencecompany/gaia/issues/919)) ([5a9c00a](https://github.com/theexperiencecompany/gaia/commit/5a9c00ad3c9e3fd65b814a95f8e97a5c9280fbbf))
* **observability:** make alerts readable and actually fireable; add coverage for 6 unmonitored failures ([#885](https://github.com/theexperiencecompany/gaia/issues/885)) ([a7c2d63](https://github.com/theexperiencecompany/gaia/commit/a7c2d63f7b88bb4d8ec45e3edcc578c994c2414c))
* **observability:** restore error cause on gmail/send-json; waive wide-event on the dev LLM stub ([280e40b](https://github.com/theexperiencecompany/gaia/commit/280e40b80ed7b674a13a7885729aa42ae2470ca1))
* **payments:** a cache deletion that fails must fail the seed, not print success ([128255c](https://github.com/theexperiencecompany/gaia/commit/128255c16613660c35729f60f7e8e79c33c9f902))
* **payments:** detect a failed cache clear without changing shared Redis semantics ([d5ef40b](https://github.com/theexperiencecompany/gaia/commit/d5ef40b3aaad0e9a80f38ae37eec5771939be626))
* **payments:** dry run for payment_setup, no secrets in stdout, bust the plan cache ([#999](https://github.com/theexperiencecompany/gaia/issues/999)) ([06d3ec9](https://github.com/theexperiencecompany/gaia/commit/06d3ec955e6feffa18ec10456d7b2729f217b380))
* **payments:** make the plan seed idempotent, typed, and loud on failure ([87eb87e](https://github.com/theexperiencecompany/gaia/commit/87eb87e3d8e6ed0c4244072e305ed5c5a1ecb4df))
* **payments:** payment_setup gets a dry run, stops leaking secrets, busts the plan cache ([f11f95b](https://github.com/theexperiencecompany/gaia/commit/f11f95bab79dd59dd96b280b24531af945741124))
* reverted gmail config id to actual ([#1076](https://github.com/theexperiencecompany/gaia/issues/1076)) ([116e758](https://github.com/theexperiencecompany/gaia/commit/116e7586e018f56f5baf491e465a9e67b680612b))
* **scripts:** drop the E402 suppression master's juicefs rewrite added ([bde66d9](https://github.com/theexperiencecompany/gaia/commit/bde66d9855511721a1a6596a23b5a83627ad7df5))
* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))
* **security:** remediate audited SSRF/IDOR/auth/webhook findings across the monorepo ([#848](https://github.com/theexperiencecompany/gaia/issues/848)) ([13f36fc](https://github.com/theexperiencecompany/gaia/commit/13f36fc07485d47b99f68d9e9e8b291d6aa1101c))
* **triggers:** gracefully handle 410 Gone during Composio trigger deletion ([#1018](https://github.com/theexperiencecompany/gaia/issues/1018)) ([08752ea](https://github.com/theexperiencecompany/gaia/commit/08752ea82f555faaee409705e2bfc9c6c543cf7d))
* **triggers:** sync all trigger schemas and slugs with live Composio API ([#1096](https://github.com/theexperiencecompany/gaia/issues/1096)) ([88d9a76](https://github.com/theexperiencecompany/gaia/commit/88d9a76a2154f97bcc12c7a7ff055b8c8351420b))
* **workflows:** compare createdAt as a string in the dormancy activity signal ([873c34b](https://github.com/theexperiencecompany/gaia/commit/873c34bed99d9dda93a9274438cbd43a98c2730a))
* **workflows:** JSON-safe tool payloads, reschedule-safe scheduled fires, break-sentinel variants ([#1067](https://github.com/theexperiencecompany/gaia/issues/1067)) ([0aa3d54](https://github.com/theexperiencecompany/gaia/commit/0aa3d54dd8ef0655fbd8a624fa315bcd8a1cb3a8))
* **workflows:** judge dormancy on every signal, not just web logins ([6d5178f](https://github.com/theexperiencecompany/gaia/commit/6d5178ff9a3a63fdd96094c2151270bf5119645f))
* **workflows:** refuse a non-positive dormancy threshold, annotate the sweep ([c78c144](https://github.com/theexperiencecompany/gaia/commit/c78c14477fffca71ff6cf29af28d846deb615077))
* **workflows:** reject --apply --dry-run, bound the sweep, unmark new-feature tests ([e316180](https://github.com/theexperiencecompany/gaia/commit/e316180dd1af587523469dbbb52a12edbd0a23e0))
* **workflows:** stop swallowing agent errors, pause dormant users' workflows ([ade20ee](https://github.com/theexperiencecompany/gaia/commit/ade20ee69bf037937f39e9190aeaf483093b976b))
* **workflows:** stop swallowing agent errors, pause dormant users' workflows ([#992](https://github.com/theexperiencecompany/gaia/issues/992)) ([ef7a421](https://github.com/theexperiencecompany/gaia/commit/ef7a42137228b6d72ade8aabc6aaf38dfe5f8b40))


### Performance Improvements

* **cache:** keep the prompt prefix stable so conversations actually hit the provider cache ([#1025](https://github.com/theexperiencecompany/gaia/issues/1025)) ([a44916d](https://github.com/theexperiencecompany/gaia/commit/a44916ddbf70ef6b1e605d20dcf91eb2049a4264))
* **cache:** stop three sources of prompt-prefix churn so conversations hit the provider cache ([#1095](https://github.com/theexperiencecompany/gaia/issues/1095)) ([9592d6e](https://github.com/theexperiencecompany/gaia/commit/9592d6eefc8d26f02a7cda13e2fd95e705ca8db5))
* **ci:** PR gate 13.4m→8.9m; parallel gate-safe master docker phase; GHCR registry layer cache ([#1064](https://github.com/theexperiencecompany/gaia/issues/1064)) ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))
* Docker layer cache moves from type=gha to GHCR type=registry ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))


### Reverts

* .next/cache seeding into the docker-web context (9a49586ca + ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))


### Documentation

* **agent:** docstring the async node twins for the docstring-coverage gate ([4d82c9a](https://github.com/theexperiencecompany/gaia/commit/4d82c9a1a913b60d4d777003a7331375fab2a9e7))
* **agents:** add type-safety ratchet rules from the comms_agent outage ([33f3304](https://github.com/theexperiencecompany/gaia/commit/33f3304995bea6f27faa7a90591cd006c8958c6a))
* **api:** note WorkOS dummy-creds and Windows IPv4 Redis gotchas for the dev bypass ([#863](https://github.com/theexperiencecompany/gaia/issues/863)) ([c1d7d30](https://github.com/theexperiencecompany/gaia/commit/c1d7d30438ecf5d7620d61de934e77e105510fd0))
* **api:** phrase the placement and casting rules as principles, not examples ([be00a8d](https://github.com/theexperiencecompany/gaia/commit/be00a8d234d403a5092705ef750f940b14ace752))
* **legal:** overhaul privacy policy and terms of service ([#901](https://github.com/theexperiencecompany/gaia/issues/901)) ([07c76e3](https://github.com/theexperiencecompany/gaia/commit/07c76e3aa340320edf9db4cd28028c0d2b039fdd))

## [0.21.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.20.0...api-v0.21.0) (2026-07-03)


### Features

* **agent:** GLM 5.2, dev model selector, harness fixes, skill rendering, OpenUI markdown ([#813](https://github.com/theexperiencecompany/gaia/issues/813)) ([b109509](https://github.com/theexperiencecompany/gaia/commit/b10950968d4927ddfe9eb32660fc8e6d5e1632a2))
* **agents:** harness hardening — visibility, resilience, retention, cache discipline ([#850](https://github.com/theexperiencecompany/gaia/issues/850)) ([bce8cab](https://github.com/theexperiencecompany/gaia/commit/bce8cab39fafa8f79dabacad9f798b862865bef5))
* **analytics:** implement subscription analytics sync and user prope… ([#810](https://github.com/theexperiencecompany/gaia/issues/810)) ([2e5426d](https://github.com/theexperiencecompany/gaia/commit/2e5426d922d9098d2da228270b5636f8de002ca8))
* **chat:** rebuild streaming on a shared turn reducer + per-conversation turn sessions ([#851](https://github.com/theexperiencecompany/gaia/issues/851)) ([de35eb5](https://github.com/theexperiencecompany/gaia/commit/de35eb59e0bf18c70e9eed4888eb2bb22ebcbf07))
* **integrations:** auto-generate rich marketplace content on publish ([#831](https://github.com/theexperiencecompany/gaia/issues/831)) ([dfcb54a](https://github.com/theexperiencecompany/gaia/commit/dfcb54ad88344c20473643f178b3bab77e61d7d9))
* **integrations:** per-host MCP favicon resolution ([#835](https://github.com/theexperiencecompany/gaia/issues/835)) ([190e4d8](https://github.com/theexperiencecompany/gaia/commit/190e4d818f143e63521922c0ff857b5fcd3656ad))
* **integrations:** short, single-use connect links on the frontend domain ([#829](https://github.com/theexperiencecompany/gaia/issues/829)) ([c75fd1e](https://github.com/theexperiencecompany/gaia/commit/c75fd1e33ee4fc4559fc2f1e1251bc46a63a8805))
* **logging:** greppable subsystem prefixes + structured wide events ([#815](https://github.com/theexperiencecompany/gaia/issues/815)) ([b4fca50](https://github.com/theexperiencecompany/gaia/commit/b4fca508e9a0bcb559c89d1d57bafde82b04e3f2))
* **openui:** adopt @openuidev/react-ui, themed to GAIA ([#830](https://github.com/theexperiencecompany/gaia/issues/830)) ([83f392b](https://github.com/theexperiencecompany/gaia/commit/83f392ba569d3ca85d53a99a07b925d0f4810c3b))
* **search:** multi-provider web search failover + fix crawl4ai in prod ([#823](https://github.com/theexperiencecompany/gaia/issues/823)) ([0b0e7ef](https://github.com/theexperiencecompany/gaia/commit/0b0e7efaf7e973dc8068893db3cdcac4e4ef8588))
* **web:** fix marketplace integration detail page (content delivery, tool names, layout) ([#801](https://github.com/theexperiencecompany/gaia/issues/801)) ([bfd7a31](https://github.com/theexperiencecompany/gaia/commit/bfd7a3101892c4d289989e3443bf6def374f8937))
* **workflow:** deliver results into linked platform chats as real messages ([#827](https://github.com/theexperiencecompany/gaia/issues/827)) ([02d3c30](https://github.com/theexperiencecompany/gaia/commit/02d3c301a8f144e6fd4e69d408e4eba2d2a99fe0))
* **workflows:** Inbox Triage -&gt; daily digest; filter Auto-Draft trigger; reseed drift + orphans ([#849](https://github.com/theexperiencecompany/gaia/issues/849)) ([0a3d74b](https://github.com/theexperiencecompany/gaia/commit/0a3d74bbf05439a7b80f9968e8b04aa8f299aaf3))
* **workflows:** workflow modal UX redesign ([#819](https://github.com/theexperiencecompany/gaia/issues/819)) ([80c7a75](https://github.com/theexperiencecompany/gaia/commit/80c7a753d2967b1ae601c2c4b814044c4a666fb5))


### Bug Fixes

* **agent:** fix O(N²) checkpoint storage via LangGraph DeltaChannel ([#818](https://github.com/theexperiencecompany/gaia/issues/818)) ([f8ce7b0](https://github.com/theexperiencecompany/gaia/commit/f8ce7b0738f814dd310b5aab78f440065148e18e))
* **api:** drop marketplace content for non-integration internal features ([#803](https://github.com/theexperiencecompany/gaia/issues/803)) ([b0e7742](https://github.com/theexperiencecompany/gaia/commit/b0e774253d36805e1d162bd603b08703f27e4791))
* **api:** make ensure_system_subtree resilient to JuiceFS I/O faults ([#820](https://github.com/theexperiencecompany/gaia/issues/820)) ([991422b](https://github.com/theexperiencecompany/gaia/commit/991422b0ea4e28167f8c06fa660bda97117d070f))
* **api:** unblock embedding sidecar event loop + cap concurrency ([#812](https://github.com/theexperiencecompany/gaia/issues/812)) ([559020d](https://github.com/theexperiencecompany/gaia/commit/559020d635636b54f2cb6becd1647383217309af))
* **chat:** show integration name instead of id in planning task header ([#807](https://github.com/theexperiencecompany/gaia/issues/807)) ([4015d56](https://github.com/theexperiencecompany/gaia/commit/4015d560349dd45255bfd39be8f3692ffe816ebb))
* **ci:** unmask the false-green test-python gate and repair the ~427 stale tests it hid ([#842](https://github.com/theexperiencecompany/gaia/issues/842)) ([1e1b371](https://github.com/theexperiencecompany/gaia/commit/1e1b371ec8b41b1e5c21992ab9ceb2a47425d670))
* **comms:** frame executor output as an internal channel only comms sees ([#800](https://github.com/theexperiencecompany/gaia/issues/800)) ([454a3a9](https://github.com/theexperiencecompany/gaia/commit/454a3a9f9dfd2e70d5b367e9a566d53bf09843df))
* **composio:** restore trigger-option dropdowns broken by user_id guard ([#825](https://github.com/theexperiencecompany/gaia/issues/825)) ([0e1cb82](https://github.com/theexperiencecompany/gaia/commit/0e1cb82d45e27438b42923a2cd011d4609af733a))
* **infra:** arq worker healthcheck must not require Infisical ([#826](https://github.com/theexperiencecompany/gaia/issues/826)) ([95d41f6](https://github.com/theexperiencecompany/gaia/commit/95d41f6a894849251a68b7c8168023cdea4358c1))
* notification tool schema and ui ([#804](https://github.com/theexperiencecompany/gaia/issues/804)) ([a10f720](https://github.com/theexperiencecompany/gaia/commit/a10f7208adb21f82fa9227447336714bdfef2d9a))
* **sandbox:** make JuiceFS mount reliable + fast (cold 76–104s → ~31s, warm ~2s) ([#811](https://github.com/theexperiencecompany/gaia/issues/811)) ([956c646](https://github.com/theexperiencecompany/gaia/commit/956c646ad86d4a804a4260a77dfac8fa32ebce5e))
* **triggers:** match workflows by Composio trigger nano-id, not UUID ([#846](https://github.com/theexperiencecompany/gaia/issues/846)) ([8183a35](https://github.com/theexperiencecompany/gaia/commit/8183a3572389b57cbc8ec43d1b11350c2905ab7b))
* **workflow:** cap per-workflow conversation (16MB) + raise Pro trigger limits ([#847](https://github.com/theexperiencecompany/gaia/issues/847)) ([5dee4b7](https://github.com/theexperiencecompany/gaia/commit/5dee4b78b474d6f46c0157eec3d5abd4b8ef4557))

## [0.20.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.19.0...api-v0.20.0) (2026-06-21)


### Features

* **chat:** queue button + MiniMax M3 hardening, model-thinking tool cards & executor reliability ([#775](https://github.com/theexperiencecompany/gaia/issues/775)) ([1ac6fb4](https://github.com/theexperiencecompany/gaia/commit/1ac6fb4af3c6d8a9589f828afb4a8c80f806c23a))
* **desktop:** Hey GAIA wake word + Siri-style assistant popup ([#746](https://github.com/theexperiencecompany/gaia/issues/746)) ([89f97e5](https://github.com/theexperiencecompany/gaia/commit/89f97e55b2b06316b0bc2d7bbffe7295e4b1b4bb))
* **skills:** user skills management in settings ([#784](https://github.com/theexperiencecompany/gaia/issues/784)) ([f05c848](https://github.com/theexperiencecompany/gaia/commit/f05c848346300c589ac3b995ba7f4fe8a0f90a4e))
* **voice:** real-time voice mode with LiveKit, observability, and voice selection ([#733](https://github.com/theexperiencecompany/gaia/issues/733)) ([6c0d212](https://github.com/theexperiencecompany/gaia/commit/6c0d2123600079daf6fc64e5f26e87f4891a2498))


### Bug Fixes

* address CodeRabbit & SonarQube feedback on develop (PR [#774](https://github.com/theexperiencecompany/gaia/issues/774)) ([#785](https://github.com/theexperiencecompany/gaia/issues/785)) ([397cbe2](https://github.com/theexperiencecompany/gaia/commit/397cbe2bf7da081b090550a4fcfe5a834cfbe762))
* **agents:** agent prompt clarity — OpenUI reliability, result surfacing, orchestration discipline ([#776](https://github.com/theexperiencecompany/gaia/issues/776)) ([1846fd7](https://github.com/theexperiencecompany/gaia/commit/1846fd75cc62f1db92d3a399dd826b3e4eb3ac8c))
* **agents:** restore subagent conversation history persistence ([#781](https://github.com/theexperiencecompany/gaia/issues/781)) ([dc6ada9](https://github.com/theexperiencecompany/gaia/commit/dc6ada9ab9bfd623afc045989169e5b7cdf26736))
* ARQ worker JuiceFS-wedge resilience + cut embedding-sidecar memory ([#789](https://github.com/theexperiencecompany/gaia/issues/789)) ([80c9b96](https://github.com/theexperiencecompany/gaia/commit/80c9b969150e62148678ddb8266696785a698925))
* **download:** resolve desktop release via API so buttons download directly ([#787](https://github.com/theexperiencecompany/gaia/issues/787)) ([a105c99](https://github.com/theexperiencecompany/gaia/commit/a105c9953f806cadcf8161ec5b9bafd4ceb55b72))
* **integrations:** unify integration cache invalidation + executor connected-integrations discovery ([#788](https://github.com/theexperiencecompany/gaia/issues/788)) ([e628151](https://github.com/theexperiencecompany/gaia/commit/e6281510e1f310d8fcf601e9ac2aeb54e5d26eb4))
* **mcp:** migrate OAuth to official SDK, fix auth detection/DCR, repair marketplace data + post-connect UX ([#782](https://github.com/theexperiencecompany/gaia/issues/782)) ([8b86ae7](https://github.com/theexperiencecompany/gaia/commit/8b86ae76adb26d694560b8f8a182c01e8a66f468))
* **sandbox:** repair lifecycle, native files API, harden coding tools ([#758](https://github.com/theexperiencecompany/gaia/issues/758)) ([347b2a4](https://github.com/theexperiencecompany/gaia/commit/347b2a43e4d59ce2bbc134481e68536749eb1e3d))
* **storage:** use f-string in juicefs mount-probe timeout warning ([#791](https://github.com/theexperiencecompany/gaia/issues/791)) ([c23d939](https://github.com/theexperiencecompany/gaia/commit/c23d939b32034c162c4abf51f43946d272265339))

## [0.19.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.18.0...api-v0.19.0) (2026-06-14)


### Features

* custom local memory engine replacing mem0 ([#750](https://github.com/theexperiencecompany/gaia/issues/750)) ([11948ea](https://github.com/theexperiencecompany/gaia/commit/11948eacbf4fe9115e058ef13aef0e2fb5ef19cd))

## [0.18.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.17.0...api-v0.18.0) (2026-06-12)


### Features

* add integration-aware chips to workflow modal ([#664](https://github.com/theexperiencecompany/gaia/issues/664)) ([b47d0e1](https://github.com/theexperiencecompany/gaia/commit/b47d0e1ccffa3d5946404d222c1c8bc81509bbf9))
* added sandbox environment ([#687](https://github.com/theexperiencecompany/gaia/issues/687)) ([e70572e](https://github.com/theexperiencecompany/gaia/commit/e70572ef010c5ea2739ba23bb9d61ae91069e461))
* **api:** add GAIA self-knowledge subagent ([#661](https://github.com/theexperiencecompany/gaia/issues/661)) ([8e456e5](https://github.com/theexperiencecompany/gaia/commit/8e456e5aae33d3b58d2afaa97ad5d10330c44848))
* **api:** add notification agent tools ([#662](https://github.com/theexperiencecompany/gaia/issues/662)) ([82ca761](https://github.com/theexperiencecompany/gaia/commit/82ca761b59df444dcfc5dca5c250e945621f2420))
* **api:** connect tool ID-only + bot-aware integration connect URL ([#742](https://github.com/theexperiencecompany/gaia/issues/742)) ([850d823](https://github.com/theexperiencecompany/gaia/commit/850d82337dfb5256821b5922d4bc33bb98b3896a))
* **api:** deliver background executor messages to bots + source metadata ([#727](https://github.com/theexperiencecompany/gaia/issues/727)) ([74054f7](https://github.com/theexperiencecompany/gaia/commit/74054f7e4cec8c0f0a58806aacf88af24ba15076))
* **api:** login-free bot connect links + session-VFS docs/tests + agent_helpers test repair ([#726](https://github.com/theexperiencecompany/gaia/issues/726)) ([b82c7f5](https://github.com/theexperiencecompany/gaia/commit/b82c7f5188fa7d44b246b315203fabbd0a8b6e8f))
* **api:** rate limit E2B sandbox creation ([#754](https://github.com/theexperiencecompany/gaia/issues/754)) ([2863075](https://github.com/theexperiencecompany/gaia/commit/286307525a870190e9ed04832b7aa9f929ee8ec1))
* **bots:** direct bot endpoints with shared BotServer ([#627](https://github.com/theexperiencecompany/gaia/issues/627)) ([357ad28](https://github.com/theexperiencecompany/gaia/commit/357ad289a9d05c19ed63e3a3dc8dc6c48e6b318c))
* **bots:** WhatsApp + Telegram media & voice support, with cross-cutting bot and API fixes ([#688](https://github.com/theexperiencecompany/gaia/issues/688)) ([80c67cc](https://github.com/theexperiencecompany/gaia/commit/80c67cc388403860b457674b7519c29903bc151c))
* deliver agent-generated files to bot users + docgen skill migration ([#734](https://github.com/theexperiencecompany/gaia/issues/734)) ([b71c062](https://github.com/theexperiencecompany/gaia/commit/b71c062054c62e6809651081c858d9bb9b484928))
* **evals:** generic personal assistant evaluation suite ([#628](https://github.com/theexperiencecompany/gaia/issues/628)) ([51663f4](https://github.com/theexperiencecompany/gaia/commit/51663f492d1b52e35816f642ce51bca8e4a1a7c0))
* **gaia-task:** Phase 0 — GaiaTask foundation with VFS, 6 agent tools, and context injection ([#573](https://github.com/theexperiencecompany/gaia/issues/573)) ([e2f70bd](https://github.com/theexperiencecompany/gaia/commit/e2f70bd6cde8fc5d4fd53e43a76e204f8a624bcd))
* improve quick actions and seed community workflows ([#666](https://github.com/theexperiencecompany/gaia/issues/666)) ([575d5ca](https://github.com/theexperiencecompany/gaia/commit/575d5caf3d218ea54827dc5a7f157fb4a6906ed3))
* **landing:** update pricing, contact, navbar, and bots showcase ([#641](https://github.com/theexperiencecompany/gaia/issues/641)) ([9b12528](https://github.com/theexperiencecompany/gaia/commit/9b12528ea5d8a7245a6c25cdde1c02853c4a8185))
* **onboarding:** revamp flow with backend intelligence pipeline and card reveal sequence ([#580](https://github.com/theexperiencecompany/gaia/issues/580)) ([23ed293](https://github.com/theexperiencecompany/gaia/commit/23ed2935e956070d9f7eb77423386e264502a349))
* **openui:** add TextDocument component with HeroUI integration ([#634](https://github.com/theexperiencecompany/gaia/issues/634)) ([e8ef248](https://github.com/theexperiencecompany/gaia/commit/e8ef248ee01ae7cd2fd83fbe810e9b47d1bea3cb))
* **openui:** extend component library, add MapBlock, fix action wiring and rendering ([#653](https://github.com/theexperiencecompany/gaia/issues/653)) ([c181998](https://github.com/theexperiencecompany/gaia/commit/c181998eea5f44fd1365f3ab0583f361f466a69f))
* per-integration custom instructions + operational self-knowledge skills ([#728](https://github.com/theexperiencecompany/gaia/issues/728)) ([92c87ff](https://github.com/theexperiencecompany/gaia/commit/92c87ff2fdda9db8e9af25cf030be1d4d7a25064))
* RabbitMQ outbound delivery to bots + self-managing agent workspace ([#729](https://github.com/theexperiencecompany/gaia/issues/729)) ([a02b1fd](https://github.com/theexperiencecompany/gaia/commit/a02b1fdd40c29e2893335f5e6838f856d7fb9950))
* Redesign chat UI, remove clutter, and enhance performance ([#678](https://github.com/theexperiencecompany/gaia/issues/678)) ([af70ebf](https://github.com/theexperiencecompany/gaia/commit/af70ebfdccc2e85230e6cb84c4ca3270b048d381))
* **retrieval:** pass intent state in LangGraph and invalidate service cache after user connects, add lazy hydration of tools ([#646](https://github.com/theexperiencecompany/gaia/issues/646)) ([da18fc4](https://github.com/theexperiencecompany/gaia/commit/da18fc4a7db5706cc621daa7bf576daa9dd9b543))
* self-hosted Langfuse alongside LangSmith ([#720](https://github.com/theexperiencecompany/gaia/issues/720)) ([570729b](https://github.com/theexperiencecompany/gaia/commit/570729b478d8388d3bc98ddc9b965b8a3dbc7745))
* show related workflows on integration pages ([#665](https://github.com/theexperiencecompany/gaia/issues/665)) ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **web:** show link previews with favicons in todo titles ([#659](https://github.com/theexperiencecompany/gaia/issues/659)) ([7faac3d](https://github.com/theexperiencecompany/gaia/commit/7faac3de979093d5cfcb34109030068a46ae9743))


### Bug Fixes

* **api,mobile:** migrate ValueError to AppError, improve Reddit logging, fix contact dedup, update EAS project ([eafd0a8](https://github.com/theexperiencecompany/gaia/commit/eafd0a8ef0b97ef90a479790c9ce7def393429f9))
* **api,web:** return 403 for disconnected integrations so logged-in users aren't shown the login modal ([#741](https://github.com/theexperiencecompany/gaia/issues/741)) ([6a8803b](https://github.com/theexperiencecompany/gaia/commit/6a8803b62a7e03c2fedffd20d2b70a12777a9b1d))
* **api:** address Composio proxy migration review feedback ([cfdd90c](https://github.com/theexperiencecompany/gaia/commit/cfdd90c03a94d1c83f58d13f8cc43a88f145a93d))
* **api:** address second-pass review on Composio proxy migration ([d056210](https://github.com/theexperiencecompany/gaia/commit/d056210d9a86d6fcbe6b2c3a9a8cba9afc028da8))
* **api:** address third-pass review on Composio proxy migration ([73d2751](https://github.com/theexperiencecompany/gaia/commit/73d27510b56f205198d4fecab9708612f7b76985))
* **api:** align Gmail contact metadataHeaders with build_contact_index ([7b0f63c](https://github.com/theexperiencecompany/gaia/commit/7b0f63c0be29f7b8e14d678c6f2e25b58810e558))
* **api:** always invalidate proxy cache on disconnect, refresh Linear docstring ([d76c86a](https://github.com/theexperiencecompany/gaia/commit/d76c86ab8f6c43667e1af07830160de32f5a8b4c))
* **api:** defensive guard on creator lookup for non-OID created_by ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **api:** harden workflow timezone resolution and add lifecycle wide events ([#644](https://github.com/theexperiencecompany/gaia/issues/644)) ([8da2a8b](https://github.com/theexperiencecompany/gaia/commit/8da2a8bf9a18c6878ca2f8afb81a8ad7e62e996e))
* **api:** invalidate tool_namespaces cache on integration status change ([#668](https://github.com/theexperiencecompany/gaia/issues/668)) ([f79ddf4](https://github.com/theexperiencecompany/gaia/commit/f79ddf46b758f8237c4fafe69e2a5fadaadd38d4))
* **api:** MCP resilience + cross-user tool leak + public-workflow agg + ChromaDB observability ([#716](https://github.com/theexperiencecompany/gaia/issues/716)) ([6a5034f](https://github.com/theexperiencecompany/gaia/commit/6a5034fcc16759905b389d445acfcb8b5f46f39c))
* **api:** persistent MCP sessions, transparent reconnect, instant OAuth ([#719](https://github.com/theexperiencecompany/gaia/issues/719)) ([3edc28d](https://github.com/theexperiencecompany/gaia/commit/3edc28d7fb97ab0bdc6b46f6aca9fcf4b4c74395))
* **api:** prevent URL hallucination in web search, improve deep research ([#663](https://github.com/theexperiencecompany/gaia/issues/663)) ([cc88a4a](https://github.com/theexperiencecompany/gaia/commit/cc88a4a27ec1de854281e65af5e1662a286ad000))
* **api:** restore query filter and surface failures in Gmail contact list ([1c9b20a](https://github.com/theexperiencecompany/gaia/commit/1c9b20a816173388a4a1cb60131e58895be3780b))
* **api:** settle/re-arm overdue reminders in schedule-type backfill ([#753](https://github.com/theexperiencecompany/gaia/issues/753)) ([df2d9e8](https://github.com/theexperiencecompany/gaia/commit/df2d9e8a55ab4bad38058d202217174556c37ba2))
* **api:** stop crawl4ai leaking Playwright browser processes ([#749](https://github.com/theexperiencecompany/gaia/issues/749)) ([a3da648](https://github.com/theexperiencecompany/gaia/commit/a3da64856f0f1635c4253d8432cb4d59268676fd))
* **bots:** chunk long messages into multiple bubbles; gate OpenUI from plain comms prompt ([#667](https://github.com/theexperiencecompany/gaia/issues/667)) ([30d08b9](https://github.com/theexperiencecompany/gaia/commit/30d08b9273be1fd6a96f9c954baef02a265e2cc4))
* Broken streaming race condition & grafana config ([#618](https://github.com/theexperiencecompany/gaia/issues/618)) ([8d02304](https://github.com/theexperiencecompany/gaia/commit/8d02304944b68c2db895be097140c946f69a836c))
* lint issues ([05b5504](https://github.com/theexperiencecompany/gaia/commit/05b5504ebcd8a42a88d75ed5250f7647eb2e8b6a))
* notifications, workflow execution & recurrence, tracked todos, Composio 1.0, calendar & chat-UI ([#736](https://github.com/theexperiencecompany/gaia/issues/736)) ([72ce1f0](https://github.com/theexperiencecompany/gaia/commit/72ce1f0fdb8ee3875f23c2d4ef63b4e97f5e7381))
* onboarding redirect loop and align 409 error handling ([#631](https://github.com/theexperiencecompany/gaia/issues/631)) ([53fbd76](https://github.com/theexperiencecompany/gaia/commit/53fbd76973cf915f1d8d0e23d990b292a2c632e0))
* **onboarding:** align 409 error shape and sync query cache on conflict ([224a07a](https://github.com/theexperiencecompany/gaia/commit/224a07a8e5cd7e6981262c9870724efcfbef86a3))
* **onboarding:** prevent post-completion redirect loop ([d050448](https://github.com/theexperiencecompany/gaia/commit/d0504488e4c28ecfb3c769225d55ab62d3723e3c))
* **onboarding:** prevent post-completion redirect loop ([#630](https://github.com/theexperiencecompany/gaia/issues/630)) ([a085792](https://github.com/theexperiencecompany/gaia/commit/a0857921a98466f5d3e5958a3beb96d44a26f671))
* platform-aware markdown formatting and OpenUI gating ([#647](https://github.com/theexperiencecompany/gaia/issues/647)) ([82de0e2](https://github.com/theexperiencecompany/gaia/commit/82de0e205b466784d3d4d20de4f1715a7ecc7f02))
* resolve PR [#618](https://github.com/theexperiencecompany/gaia/issues/618) review comments ([#619](https://github.com/theexperiencecompany/gaia/issues/619)) ([04d07e9](https://github.com/theexperiencecompany/gaia/commit/04d07e998e9ff76a4f2b89b485b6c5dca7002c9f))
* resolve streaming race condition and missing UI messages ([#617](https://github.com/theexperiencecompany/gaia/issues/617)) ([72c26e0](https://github.com/theexperiencecompany/gaia/commit/72c26e0ecfc2880404f561ac99b4934b74e6bcb9))
* **security:** patch 6 high-confidence vulnerabilities from audit ([#656](https://github.com/theexperiencecompany/gaia/issues/656)) ([a24cf7d](https://github.com/theexperiencecompany/gaia/commit/a24cf7d1d0c8d037f23457da23450e76916ca11b))
* **sonar:** resolve SonarQube quality-gate findings for develop→master ([#738](https://github.com/theexperiencecompany/gaia/issues/738)) ([af0be97](https://github.com/theexperiencecompany/gaia/commit/af0be97dcebf3ef7f307d4172123aa47a4c8905a))
* update litellm version from transitive dependency of opik ([a70a1e1](https://github.com/theexperiencecompany/gaia/commit/a70a1e1c04d80b4e6cee7b9b99f2019311dcb3f3))
* **workflows:** consistent creator avatar across cards and detail pages ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **workflows:** make slug the canonical identifier for public workflows ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))


### Performance Improvements

* **api:** chat-stream input cost ~46% lower via byte-stable prompt caching + accurate billing ([#651](https://github.com/theexperiencecompany/gaia/issues/651)) ([d0b9ce4](https://github.com/theexperiencecompany/gaia/commit/d0b9ce4f3b64b0b1ce1dcf3d2b97b1959f49cfb8))
* **api:** cut backend memory by dropping unused heavy imports ([#706](https://github.com/theexperiencecompany/gaia/issues/706)) ([02d4764](https://github.com/theexperiencecompany/gaia/commit/02d4764070dccbb0a69815170d3a3733d41e71fb))
* **ci:** optimize pipeline with Dagger Cloud, Nx cache, and reduced overhead ([#620](https://github.com/theexperiencecompany/gaia/issues/620)) ([4d63ffd](https://github.com/theexperiencecompany/gaia/commit/4d63ffd7437198aa9980091d37cb319153d93543))
* Optimise landing page, reduce memory & workers, added more Evals & TextContent in OpenUI ([#638](https://github.com/theexperiencecompany/gaia/issues/638)) ([dbcecde](https://github.com/theexperiencecompany/gaia/commit/dbcecde79e0c6909a5d255a803f5337f0446cd3c))
* **web:** fix landing SSR bailout + Cloudflare/OpenNext deploy + LCP 6s→0.47s ([#740](https://github.com/theexperiencecompany/gaia/issues/740)) ([b94b51a](https://github.com/theexperiencecompany/gaia/commit/b94b51af387272583dcf546d6bd7b2adaa603104))
* **workspace:** event-driven workspace materialization + chat title fix ([#751](https://github.com/theexperiencecompany/gaia/issues/751)) ([ffa7054](https://github.com/theexperiencecompany/gaia/commit/ffa7054b27d26178a3f8c59685c5f886c143ade8))


### Documentation

* Add Apr 5 release notes ([#610](https://github.com/theexperiencecompany/gaia/issues/610)) ([ddb20cf](https://github.com/theexperiencecompany/gaia/commit/ddb20cf5e03a083346398ca2c8b4c525eeac467c))

## [0.17.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.16.0...api-v0.17.0) (2026-04-05)


### Features

* Add custom integration tools to gather context ([#534](https://github.com/theexperiencecompany/gaia/issues/534)) ([e256633](https://github.com/theexperiencecompany/gaia/commit/e256633270452e43e53acf2dcdd6bfca5b4bb0ec))
* Add script to populate GAIA's knowledge base from markdown and include initial GAIA documentation. ([d359181](https://github.com/theexperiencecompany/gaia/commit/d359181821c53e4237903b33c5b101c387af0af1))
* added support for artifacts ([#547](https://github.com/theexperiencecompany/gaia/issues/547)) ([bf95597](https://github.com/theexperiencecompany/gaia/commit/bf95597efedb2ab1dd9f87ee9d5c9e4df13aaaff))
* **analytics:** add PostHog analytics to bots ([#599](https://github.com/theexperiencecompany/gaia/issues/599)) ([af894bf](https://github.com/theexperiencecompany/gaia/commit/af894bfe8a1bdeacbb99c6ccea487d3b8ac14554))
* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **analytics:** audit and wire up all PostHog events, remove wrapper abstractions ([61bca75](https://github.com/theexperiencecompany/gaia/commit/61bca759fdbd0c52d1184e8da6600baead7c10e2))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))
* Deep research tool, free-tier search fallbacks, and rate limit UI ([#530](https://github.com/theexperiencecompany/gaia/issues/530)) ([8e00025](https://github.com/theexperiencecompany/gaia/commit/8e00025a422426fa36e82e6a6e59f719e5c8e702))
* Enhance calendar event creation with attendee and Google Meet support, and refactor meeting invite skills. ([dd2100c](https://github.com/theexperiencecompany/gaia/commit/dd2100cb5d330a2d948a5a756f1f905309bb1b91))
* implement MCP Apps Builder ([#533](https://github.com/theexperiencecompany/gaia/issues/533)) ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* Implement streaming for calendar data to the frontend and refine calendar tool functionalities, including a new Composio/Langchain patch. ([2f2dfe9](https://github.com/theexperiencecompany/gaia/commit/2f2dfe9fc8f1c25cbad449d8f3613cab076891ff))
* **marketplace:** add native integrations to marketplace page ([#556](https://github.com/theexperiencecompany/gaia/issues/556)) ([1952869](https://github.com/theexperiencecompany/gaia/commit/1952869887ab744fda2122b87bed23b1212b48b8))
* **observability:** comprehensive Grafana dashboard overhaul + alerting ([a942b4f](https://github.com/theexperiencecompany/gaia/commit/a942b4f09ef68fc600223bd7957281f59e693b0f))
* OpenUI Lang integration for generative UI rendering ([#554](https://github.com/theexperiencecompany/gaia/issues/554)) ([5652824](https://github.com/theexperiencecompany/gaia/commit/5652824752cedad9ea8b76d59b01310b8724653d))
* structured logging and Grafana observability stack ([#548](https://github.com/theexperiencecompany/gaia/issues/548)) ([be96cc0](https://github.com/theexperiencecompany/gaia/commit/be96cc05ff3b3e9d49877479f11d996fcbf04bb3))
* **whatsapp:** integrate WhatsApp via Kapso ([#581](https://github.com/theexperiencecompany/gaia/issues/581)) ([c870d16](https://github.com/theexperiencecompany/gaia/commit/c870d16ef63cc103c6ce465cf029f17b449c91a3))


### Bug Fixes

* **analytics:** address PR [#579](https://github.com/theexperiencecompany/gaia/issues/579) review comments ([5461a05](https://github.com/theexperiencecompany/gaia/commit/5461a05a253a19713d042a7dd7d4ad458ada1d16))
* **analytics:** fix all review issues ([2b6f2a5](https://github.com/theexperiencecompany/gaia/commit/2b6f2a5ecec1325bc4b0d8fd241a9ec264a78c0a))
* **api:** align builtin skill tool slugs with Composio inventory ([#527](https://github.com/theexperiencecompany/gaia/issues/527)) ([095cfaa](https://github.com/theexperiencecompany/gaia/commit/095cfaaabb7269507dbbb7525ac01127ede95825))
* **api:** backend resilience — prevent event loop starvation and outage recurrence ([#596](https://github.com/theexperiencecompany/gaia/issues/596)) ([7330aca](https://github.com/theexperiencecompany/gaia/commit/7330aca70e4fb80fec5492a1c527afef38025f96))
* **api:** harden crawl4ai batching and profile crawl timeouts ([#604](https://github.com/theexperiencecompany/gaia/issues/604)) ([a6e0891](https://github.com/theexperiencecompany/gaia/commit/a6e0891d31909290b6cc83bac82fbd59e585502c))
* **api:** overhaul todo cache invalidation to cover all filtered views ([59db8ec](https://github.com/theexperiencecompany/gaia/commit/59db8ec2de0ec704d5a513b5be0aa34cb03d582a))
* **comms,toast:** content-length prompt rules and toast title overflow ([d5f7f8b](https://github.com/theexperiencecompany/gaia/commit/d5f7f8bbaa35040ca131f2a544f51d50b39175c8))
* Docker version issues & system workflows instructions. ([#542](https://github.com/theexperiencecompany/gaia/issues/542)) ([ef9f3cc](https://github.com/theexperiencecompany/gaia/commit/ef9f3ccf7f2ce66bf63d65fc0c70f4b75e77a5d3))
* Enhance caching logic in research tool and improve type validation in utility functions ([731be49](https://github.com/theexperiencecompany/gaia/commit/731be4953f2c0e8597c8020c56cb124ea9f57b41))
* Enhance MCPClient connection handling with token refresh and status updates on auth errors ([#528](https://github.com/theexperiencecompany/gaia/issues/528)) ([420e4dd](https://github.com/theexperiencecompany/gaia/commit/420e4dd4e15724b6641ff74b929e714d121ffe5d))
* enhance meeting preparation and reminder prompts for calendar and email workflows ([8f2e6df](https://github.com/theexperiencecompany/gaia/commit/8f2e6dfb9ffe75bc1e336c58aa6f433ab8289588))
* Improve error handling and logging in subagent tool invocation; enhance research tool depth validation; update token management error logging; refine search utility URL validation ([#536](https://github.com/theexperiencecompany/gaia/issues/536)) ([d34b0ae](https://github.com/theexperiencecompany/gaia/commit/d34b0ae0cf1ceb045fe4ad82873bb038f0884ec7))
* **mcp-sandbox-proxy:** enhance parent origin detection for postMessage ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* **MCPAppRenderer:** improve error handling and adjust app height for better layout ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* **observability:** mypy Coroutine types + per-worker Redis DB for tests ([04e27a0](https://github.com/theexperiencecompany/gaia/commit/04e27a0fe2f2cfa9fc8533a3e902cc1f2256caa6))
* **payment:** allow customers to edit billing address country in payments ([#597](https://github.com/theexperiencecompany/gaia/issues/597)) ([fa983c1](https://github.com/theexperiencecompany/gaia/commit/fa983c15eae6fb931a3a3aa8ad94276677ebb8d2))
* **seo:** sitemap fixes and human-readable slugs ([#562](https://github.com/theexperiencecompany/gaia/issues/562)) ([38a8e94](https://github.com/theexperiencecompany/gaia/commit/38a8e94389d3fdbcd4c024c11bfdf53aa278daca))


### Performance Improvements

* **todos:** Comprehensive performance and UX improvements ([#566](https://github.com/theexperiencecompany/gaia/issues/566)) ([cf5f7d4](https://github.com/theexperiencecompany/gaia/commit/cf5f7d49665da38ebf014efae6c24237df8e3121))
* Vercel React best practices — 127 files, 62 rules ([#563](https://github.com/theexperiencecompany/gaia/issues/563)) ([899ea36](https://github.com/theexperiencecompany/gaia/commit/899ea3666cdccc95d282f2e921b7be639ffeaf36))


### Documentation

* add guides section with screenshots and content ([#561](https://github.com/theexperiencecompany/gaia/issues/561)) ([3cbc9c1](https://github.com/theexperiencecompany/gaia/commit/3cbc9c1e9cf6a1a5d96d1e07c44131c3c386fc2a))

## [0.16.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.15.0...api-v0.16.0) (2026-02-27)


### Features

* enhance workflow creation and error handling; update dependencies and clean up code ([32e7c96](https://github.com/theexperiencecompany/gaia/commit/32e7c960737f2884463a3b4191acafbff158b405))
* enhance workflow creation and update error handling, improve protocol registration, and add auth redirecting support ([ca47821](https://github.com/theexperiencecompany/gaia/commit/ca47821533ff0046af48ea776dc55776eca69e28))
* enhance workflow prompts and descriptions for improved clarity and functionality ([9db8395](https://github.com/theexperiencecompany/gaia/commit/9db8395b5b442ec4b34135d3e3d9c50c048e0528))
* Implement system workflows for Gmail and Google Calendar integrations ([#503](https://github.com/theexperiencecompany/gaia/issues/503)) ([ff90689](https://github.com/theexperiencecompany/gaia/commit/ff906890d7629ecdd3107b8563b76ba804a48ca4))
* langchain middleware implementation, VFS and skills support ([#515](https://github.com/theexperiencecompany/gaia/issues/515)) ([65d1fde](https://github.com/theexperiencecompany/gaia/commit/65d1fde5bdc988bea0ce617a5994483b076262b6))
* optimize Docker images, prune unused API deps, fix landing timezone ([1fc1a46](https://github.com/theexperiencecompany/gaia/commit/1fc1a464e691a7db85937db64b7ebf1b2fdd1c21))
* optimize Docker images, prune unused API deps, fix landing timezone ([#524](https://github.com/theexperiencecompany/gaia/issues/524)) ([5acd831](https://github.com/theexperiencecompany/gaia/commit/5acd8313e1067a22da66d5bb90dcf2ff545ae9b7))
* remove unused Google OAuth settings and related functions from the codebase ([bc74bac](https://github.com/theexperiencecompany/gaia/commit/bc74bac018b4d01f9325ae8ba8c22a1555d1a63c))
* Revamp desktop application startup with deep linking, splash screen, auto-updater, and modular window management. ([4a5687c](https://github.com/theexperiencecompany/gaia/commit/4a5687c5855e0a6dd5a9281b1bc98fcdef8850a9))
* Revamp desktop application with deep linking, splash screen, and modular window management ([#520](https://github.com/theexperiencecompany/gaia/issues/520)) ([78882df](https://github.com/theexperiencecompany/gaia/commit/78882df035643bea672b14eefc0113cfcc7f1df3))
* **workflows:** split display description and execution prompt ([#504](https://github.com/theexperiencecompany/gaia/issues/504)) ([adf2494](https://github.com/theexperiencecompany/gaia/commit/adf2494a19548ff3cb0a13a1ce250a69ef13e5ad))
* **workflows:** split display description and execution prompt ([#504](https://github.com/theexperiencecompany/gaia/issues/504)) ([#516](https://github.com/theexperiencecompany/gaia/issues/516)) ([8520838](https://github.com/theexperiencecompany/gaia/commit/85208383971d7ea35ff3fe11026cef34ca6b06b1))


### Bug Fixes

* Add Google OAuth client ID and secret to ProductionSettings ([0c5707f](https://github.com/theexperiencecompany/gaia/commit/0c5707f8d65c8a0de871a0b1591daf8ae14cd792))
* Adjust ownership and permissions in Dockerfiles for better user access ([99637d6](https://github.com/theexperiencecompany/gaia/commit/99637d68c58cff970b7e7f3fbd9c1f38712ea109))
* **api:** harden explore workflow payload for description/prompt split ([9a6e678](https://github.com/theexperiencecompany/gaia/commit/9a6e678998b6a9f358c864169f1e3e6a29c28692))
* enhance desktop server shutdown reliability, update splash screen appearance, and refine login UI styling. ([6934f06](https://github.com/theexperiencecompany/gaia/commit/6934f06586269a5ab4b64101977fd79513d876f1))
* Update deployment scripts and Docker configurations for improved service verification and environment setup ([f5945da](https://github.com/theexperiencecompany/gaia/commit/f5945da2d5e335e3f281c5dcff6c0efc8a2bc837))
* Update Dockerfiles to set ownership for libs directory ([#526](https://github.com/theexperiencecompany/gaia/issues/526)) ([a500acc](https://github.com/theexperiencecompany/gaia/commit/a500acc60c642ad3133aeb16d44a37f219effa6e))
* Update Dockerfiles to set ownership for libs directory to ensure setuptools can create gaia_shared.egg-info ([bdbaba5](https://github.com/theexperiencecompany/gaia/commit/bdbaba58ad89ea7ca2a953c942af43152f719198))

## [0.15.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.14.0...api-v0.15.0) (2026-02-23)


### Features

* Add a dedicated bots landing page and remove the unauthenticated bot mention API endpoint. ([6f901af](https://github.com/theexperiencecompany/gaia/commit/6f901affccfaaf63765952956cee627e7f95cec1))
* Add Bots, CLI, Added skills in codebase ([#487](https://github.com/theexperiencecompany/gaia/issues/487)) ([206675b](https://github.com/theexperiencecompany/gaia/commit/206675bf79e41da50e9f1870e854783a22dee785))
* Add integration status to API responses and display it in bot settings, fetching all user integrations. ([7153447](https://github.com/theexperiencecompany/gaia/commit/71534470e10e41e4c04db227e8adfd5e2a4e947f))
* Add Telegram bot, enhance platform linking with user profile data, and centralize bot command documentation. ([d8a3b55](https://github.com/theexperiencecompany/gaia/commit/d8a3b55da6c97403d196a193eb92b725ced656be))
* **api:** add comprehensive bot platform integration endpoints ([8c0050a](https://github.com/theexperiencecompany/gaia/commit/8c0050a270e34122663f666f9b5890d1397a75cf))
* **bots:** implement security hardening and UX enhancements ([d93e3c4](https://github.com/theexperiencecompany/gaia/commit/d93e3c42af1e79b79db1acdaab3c1b9f43d6608a))
* CLI (Command LIne Interface) to make it easy to self-host and contribute ([#431](https://github.com/theexperiencecompany/gaia/issues/431)) ([c6772df](https://github.com/theexperiencecompany/gaia/commit/c6772dfd60f1e60e7d559638ff133d40b3a65909))
* Enhance bot streaming stability and implementation, add Discord bot landing page, and update bot documentation. ([82024be](https://github.com/theexperiencecompany/gaia/commit/82024be147391761b2f6f88168d77d9e0739eb61))
* Enhance streaming chat reliability with server-sent keepalives, client-side retries for transient errors, and adjusted timeouts. ([a0cd51d](https://github.com/theexperiencecompany/gaia/commit/a0cd51d2d20544bb5599e7d0d7aa0d698b2fcf1a))
* Implement bot API key authentication middleware and add Discord help and settings commands. ([a5549e9](https://github.com/theexperiencecompany/gaia/commit/a5549e9ee16a7686c96cba365cbb28b75bce5d46))
* Implement secure platform linking using link tokens and enhance WorkOS SSO with return URL handling. ([d0b1caf](https://github.com/theexperiencecompany/gaia/commit/d0b1caf7b72716d24ee740abdf2dca2eee1c7923))
* Introduce `/stop` and `/unlink` bot commands with supporting API endpoint and documentation updates. ([eabf7e7](https://github.com/theexperiencecompany/gaia/commit/eabf7e72844dc0ea59170ec8c77f9580ccdf99ce))
* Introducing GAIA bots ([#485](https://github.com/theexperiencecompany/gaia/issues/485)) ([c47c6b8](https://github.com/theexperiencecompany/gaia/commit/c47c6b839484181a0b465b87a11261ed4e83cc70))
* Multi channel notifications - Telegram, Discord ([#493](https://github.com/theexperiencecompany/gaia/issues/493)) ([27f601a](https://github.com/theexperiencecompany/gaia/commit/27f601a475bac044a9db6ca3add8b770dd239336))
* refactor bot streaming logic and remove unused weather and search commands ([1aff731](https://github.com/theexperiencecompany/gaia/commit/1aff7314c598f03efc37fc110d0dd95423c059a5))


### Bug Fixes

* add user_id ([3f9355f](https://github.com/theexperiencecompany/gaia/commit/3f9355fde382302e29d7ae2779ae9d5058843359))
* add user_id fallback from metadata in handoff and retrieval ([2864695](https://github.com/theexperiencecompany/gaia/commit/28646952d514f4595cafae96876f54fda102c3bd))
* **bots:** add public context restriction, mention stripping, and rate limit UX ([ac553fb](https://github.com/theexperiencecompany/gaia/commit/ac553fbc71fcd4f550e27fedf65a07bd9802816a))
* **bots:** Comprehensive audit — fix deployment, security, and functional bugs ([e83a7b7](https://github.com/theexperiencecompany/gaia/commit/e83a7b7b590c512827541567c94c4d12797aef8c))
* implement /new command and resolve Discord bot timeout issues ([eab9872](https://github.com/theexperiencecompany/gaia/commit/eab9872fb530aaf255d379d741c287e5357673b5))
* improve error handling and variable naming in TelegramChannelAdapter ([c623f5f](https://github.com/theexperiencecompany/gaia/commit/c623f5f3f68c0c8bcdb5c3dd0c5df333c463f1aa))
* **mcp:** Raise ValueError for missing OAuth token in MCPClient ([b31263f](https://github.com/theexperiencecompany/gaia/commit/b31263f00e6bb42de89db835e6d0f582af20f1fa))
* normalize user dict ([6fb093c](https://github.com/theexperiencecompany/gaia/commit/6fb093cb534babd5cbc879b30f90d035686b44ce))
* resolve subagent web_search_tool KeyError and OpenRouter credit issues ([ebdd1fd](https://github.com/theexperiencecompany/gaia/commit/ebdd1fdeb583c72a2ce3fc5e9c2ed0bd5a99b2fe))
* update pre-commit config to exclude additional tsconfig.json files and improve code formatting in various scripts ([23e78ad](https://github.com/theexperiencecompany/gaia/commit/23e78ad0275ad623a723f7c4e79076bc651aa96f))


### Performance Improvements

* optimize agent flow latency for tool execution ([#483](https://github.com/theexperiencecompany/gaia/issues/483)) ([8670fdb](https://github.com/theexperiencecompany/gaia/commit/8670fdbf3669df15ee95ae6cf5c6ad3b4436c60c))

## [0.14.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.13.0...api-v0.14.0) (2026-02-16)


### Features

* Add unified PostHog analytics tracking across frontend and backend ([#456](https://github.com/theexperiencecompany/gaia/issues/456)) ([744902e](https://github.com/theexperiencecompany/gaia/commit/744902ed37a2096f0b3c5e0dad016a5af9868c6d))
* automatic creation of workflows ([#459](https://github.com/theexperiencecompany/gaia/issues/459)) ([f8391a2](https://github.com/theexperiencecompany/gaia/commit/f8391a2f983063b7059b79bcb169b2717b1e8e19))
* Comprehensive Posthog setup, fix: MCP related issues ([#458](https://github.com/theexperiencecompany/gaia/issues/458)) ([2e25e0b](https://github.com/theexperiencecompany/gaia/commit/2e25e0b9defac009d74c938e11f0f31bee0c2bae))
* **pricing:** Update pricing plans to reflect new $30/month tier and adjust limits ([#469](https://github.com/theexperiencecompany/gaia/issues/469)) ([25e7f25](https://github.com/theexperiencecompany/gaia/commit/25e7f252f69684138851efab7fefe2aad7bebcea))
* Update Tool calling works blog & manifesto, and minor landing p… ([#477](https://github.com/theexperiencecompany/gaia/issues/477)) ([10ddc7b](https://github.com/theexperiencecompany/gaia/commit/10ddc7be52907bb2810114234418787aad257bd8))
* Update Tool calling works blog & manifesto, and minor landing page improvements ([#476](https://github.com/theexperiencecompany/gaia/issues/476)) ([fc98e21](https://github.com/theexperiencecompany/gaia/commit/fc98e21e1362361051844b76daad82958c7cd061))
* **workflows:** Add execution history tracking and UI ([#461](https://github.com/theexperiencecompany/gaia/issues/461)) ([c351046](https://github.com/theexperiencecompany/gaia/commit/c3510469cbce74cf031e08a138dae23cf6d62035))
* **workflows:** improve MCP orchestration and improve tooling, indexing, execution history ([#462](https://github.com/theexperiencecompany/gaia/issues/462)) ([7f79f14](https://github.com/theexperiencecompany/gaia/commit/7f79f14304cf1530a761bfcd375a75d121eddd65))


### Bug Fixes

* Bug fixes related to integration names, sidebar, MCP ([#478](https://github.com/theexperiencecompany/gaia/issues/478)) ([4124592](https://github.com/theexperiencecompany/gaia/commit/412459236c9ea12eca5edb909f618c16f20acfd7))
* idempotency for incoming webhhooks from dodpayments ignoring already processed webhooks ([#474](https://github.com/theexperiencecompany/gaia/issues/474)) ([e2157c8](https://github.com/theexperiencecompany/gaia/commit/e2157c895c09d682e94a864b3fa6e05887087284))
* Make scheduled tasks timezone-aware and reschedule past tasks to prevent Redis PSETEX errors. ([5241b85](https://github.com/theexperiencecompany/gaia/commit/5241b8538c819963c59e6de18287eb04210e3e3d))
* Normalize MCP Namespaces, Improve Tool Indexing, and Add Integration Cleanup, and minor fixes ([#460](https://github.com/theexperiencecompany/gaia/issues/460)) ([f47389c](https://github.com/theexperiencecompany/gaia/commit/f47389caf675d5e873ccf6284969dece0b3c3b17))
* Posthog MCP not being connected, schema breaking. Updated twitter toolkit, and other mcp fixes ([#457](https://github.com/theexperiencecompany/gaia/issues/457)) ([8772df6](https://github.com/theexperiencecompany/gaia/commit/8772df6c54dfbeb49ed2df7b6d0b3726bebb199b))

## [0.13.0](https://github.com/theexperiencecompany/gaia/compare/api-v0.12.1...api-v0.13.0) (2026-01-30)

### Features

- enhance background task management and fix bot configuration keys to be optional ([#441](https://github.com/theexperiencecompany/gaia/issues/441)) ([5de0c96](https://github.com/theexperiencecompany/gaia/commit/5de0c960740d813e45e46ef3c8074d40ce1fd6d6))
- enhance background task management and improve message persistence handling ([16a28f2](https://github.com/theexperiencecompany/gaia/commit/16a28f22ad9c441817a1fef8c6a535781bc654aa))
- make bot configuration keys optional in ProductionSettings ([6e243ea](https://github.com/theexperiencecompany/gaia/commit/6e243ea534aa26045f81b2e7948c0b2d7d9bece4))

### Bug Fixes

- Bump `gaia` package version and correct `seed_explore_workflows` script usage instructions ([c75d88b](https://github.com/theexperiencecompany/gaia/commit/c75d88be2f1f511f1743ae3accdaa50b622f9287))
- Minor patches (30th Jan) ([#448](https://github.com/theexperiencecompany/gaia/issues/448)) ([45f060a](https://github.com/theexperiencecompany/gaia/commit/45f060a660d580ec41d268e91f6f89d0f9d24664))
- Minor patches 30 jan ([#447](https://github.com/theexperiencecompany/gaia/issues/447)) ([5a732d6](https://github.com/theexperiencecompany/gaia/commit/5a732d66ac374fe5602f77dccb7f9126ed74b659))
- update affected projects check in build workflow and add projectType to api project configuration ([415b2bc](https://github.com/theexperiencecompany/gaia/commit/415b2bc77cf35efbb16d466f40bdd2a3a2ee5a70))
- update affected projects check in build workflow and add projectType to api project configuration ([#446](https://github.com/theexperiencecompany/gaia/issues/446)) ([d57b5ac](https://github.com/theexperiencecompany/gaia/commit/d57b5ac01fd22e6713db1e038d5baf8858cc5ca2))

## [0.12.1](https://github.com/theexperiencecompany/gaia/compare/api-v0.12.0...api-v0.12.1) (2026-01-28)

### Features

- add email compose and accordion components, and update mobile auth callback URI. ([cbbd7ee](https://github.com/theexperiencecompany/gaia/commit/cbbd7ee79792df7d8a3239041abc91dccca1bf8f))
- Add new `voice-agent` app to monorepo and introduce shared Python and TypeScript libraries ([#403](https://github.com/theexperiencecompany/gaia/issues/403)) ([3537679](https://github.com/theexperiencecompany/gaia/commit/353767926fc65d591aabca0ee16e744d5b2c11bd))
- Add new `voice-agent` application and introduce shared Python and TypeScript libraries with updated project configuration. ([5f3d854](https://github.com/theexperiencecompany/gaia/commit/5f3d854d1b80e56529f3592c465e26da5ce20451))
- add NotificationProvider and UI updates ([#422](https://github.com/theexperiencecompany/gaia/issues/422)) ([8608485](https://github.com/theexperiencecompany/gaia/commit/8608485f6e4e3372af6919b1c22cd5cb38804642))
- backend set up for register and deregister device token ([04f37d6](https://github.com/theexperiencecompany/gaia/commit/04f37d6bddafb79b608e335a97dbdbfd8a3b1691))
- Implement bearer token authentication for mobile clients, update app configuration ([26d3012](https://github.com/theexperiencecompany/gaia/commit/26d3012473c066b49e21e252c5e322435d1df7d3))
- Implement secure WebSocket authentication via subprotocols and enhance notification error handling for mobile. ([ac16851](https://github.com/theexperiencecompany/gaia/commit/ac168518566a45b1b1db874a8e03a52c1c49ab15))
- init push noti det up ([1d1e0cd](https://github.com/theexperiencecompany/gaia/commit/1d1e0cd66e09a8ee79c4c186ac00e435af67ca3c))
- Introduce chat streaming functionality and integreate Hero UI native ([#410](https://github.com/theexperiencecompany/gaia/issues/410)) ([186e0cb](https://github.com/theexperiencecompany/gaia/commit/186e0cbec1344bb218d783da50cb2a1931f7a305))
- Introduce initial implementations for Discord, Slack, and Telegram bots with supporting API endpoints and shared utilities. ([08f3b55](https://github.com/theexperiencecompany/gaia/commit/08f3b55cbd36771c212a15787f8ab3b882d3d15d))
- **notifications:** add token validation and device limit enforcement ([d8ae2d5](https://github.com/theexperiencecompany/gaia/commit/d8ae2d536b931a87ab9c950ed77c89eec04a74e7))
- **notifications:** enhance push notification handling and add Firebase setup instructions ([0c5c299](https://github.com/theexperiencecompany/gaia/commit/0c5c299572d47cbdecfb38fd370976203985d8ea))
- **notifications:** implement device token management for push notifications ([2137b56](https://github.com/theexperiencecompany/gaia/commit/2137b565525023200cde8c5d89a78525c6349fca))
- **notifications:** implement real-time notifications via WebSocket and add related hooks ([2756256](https://github.com/theexperiencecompany/gaia/commit/27562566d6ed826161decaadd5d146968106f76c))
- prompt optimization for memory ([#436](https://github.com/theexperiencecompany/gaia/issues/436)) ([cfb7dc1](https://github.com/theexperiencecompany/gaia/commit/cfb7dc1399c132ceee3ddb55a2b2a940b1851422))
- prompt optimization for memory ([#436](https://github.com/theexperiencecompany/gaia/issues/436)) ([#440](https://github.com/theexperiencecompany/gaia/issues/440)) ([b33125d](https://github.com/theexperiencecompany/gaia/commit/b33125d3d60402d019d10173d51b8861848cf76a))
- Public Integrations and MCP with Marketplace page ([#430](https://github.com/theexperiencecompany/gaia/issues/430)) ([1ba6055](https://github.com/theexperiencecompany/gaia/commit/1ba6055f8d81c223d33ffc89d0ece1a6d28fa74b))
- push notification for mobile app ([#421](https://github.com/theexperiencecompany/gaia/issues/421)) ([a00820f](https://github.com/theexperiencecompany/gaia/commit/a00820feafa8288488384d1f9ffdcfcaf4431cb7))
- Replace system message deletion with a new node to manage system prompts, preserving memory messages and updating agent graph hooks. ([903eb15](https://github.com/theexperiencecompany/gaia/commit/903eb15db3649d511f79e07045389d896938f258))

### Bug Fixes

- Add docker push to docker:build commands to push images to GHCR ([b4749b8](https://github.com/theexperiencecompany/gaia/commit/b4749b8e8bbd8cf8b3c5cfa36476129d0b0cd760))
- **ci:** Update Docker build commands to include additional image tags for API and voice-agent applications ([878fdbb](https://github.com/theexperiencecompany/gaia/commit/878fdbbec7a387e9046ed48084c4d7298b7090fa))
- **ci:** Update Dockerfiles to use `uv run` for command execution in API and voice-agent applications ([#407](https://github.com/theexperiencecompany/gaia/issues/407)) ([7739606](https://github.com/theexperiencecompany/gaia/commit/7739606cdd390e16b8b3d2889daea7fc42e2ca40))
- Correct Infisical machine identity variable typo, update Dockerfiles to use `uv sync` for dependency installation, and add error handling to voice agent command execution. ([aec25ce](https://github.com/theexperiencecompany/gaia/commit/aec25ce706ed793e1cb3ddd207fbc35529b1194d))
- fixed deps group issues in api ([6a5b2e5](https://github.com/theexperiencecompany/gaia/commit/6a5b2e50840fbcf95d8795ea0e109137f8da9b0b))
- no tool results error ([#416](https://github.com/theexperiencecompany/gaia/issues/416)) ([3006d26](https://github.com/theexperiencecompany/gaia/commit/3006d26275f4b04a0b41d639d4df15fab7b5ef12))
- **notifications:** refactor push notification setup and improve token management ([5f465a3](https://github.com/theexperiencecompany/gaia/commit/5f465a3e251be3db89f2cfd6752153c5413bfb4e))
- streaming issues and minor bugs ([#429](https://github.com/theexperiencecompany/gaia/issues/429)) ([98bb4d7](https://github.com/theexperiencecompany/gaia/commit/98bb4d7ea1ca4f4827093b3062d638a240d689f7))
- temporary removed auto-loading of tools in prod ([2fc4315](https://github.com/theexperiencecompany/gaia/commit/2fc4315f254a882aaf90aba6f9e85ebdbfa27e73))
- Update Dockerfiles to use `uv run` for command execution in API and voice-agent applications ([600a74d](https://github.com/theexperiencecompany/gaia/commit/600a74de0812a528417e41f86cc09ad0c81dea43))
- update mobile redirect URI to use settings configuration ([bc38985](https://github.com/theexperiencecompany/gaia/commit/bc38985b5b5c9df08ac951165bbf79e58094ef88))

### Code Refactoring

- Add voice agent as an app in monorepo with python shared packages ([#404](https://github.com/theexperiencecompany/gaia/issues/404)) ([6ce927e](https://github.com/theexperiencecompany/gaia/commit/6ce927e3343347c398f55b5a494fb72f050637a3))

## 0.12.0 (2025-12-21)

## What's Changed

- feat: Add keyboard shortcuts in navigation, fixed workflow generation from todos by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/379
- chore(release): configure independent versioning for all apps in monorepo by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/385
- feat: Reply to message by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/386
- fix: update Docker Compose production file path in deploy workflow by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/384
- feat: Add support for Unread chats post onboarding and after running workflows by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/388
- refactor: Workflows step generation should be abstract instead of specific tool names. Refactored frontend to use zustand for state management. by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/387
- Revert "feat: Add support for Unread chats" by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/390
- feat: Add support for Unread conversations by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/392
- release: v0.12.0 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/393
- feat: Add "Tools We Love" page and related components by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/394
- feat: Add "Tools We Love" page and release please configuration changes (#394) by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/396

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/api-v0.11.0...api-v0.12.0

## [0.11.0](https://github.com/theexperiencecompany/gaia/compare/v0.10.1...v0.11.0) (2025-12-19)

### release

- v0.11.0 - New Monorepo setup using NX, Beta Desktop & Mobile app setup, Voice Mode etc ([#378](https://github.com/theexperiencecompany/gaia/issues/378)) ([8e72443](https://github.com/theexperiencecompany/gaia/commit/8e72443a1f56edf8e864cd0258ba26f03c81ddc1))

### Features

- Implement WorkOS mobile SSO and enhance sidebar UI with a new user dropdown menu and updated icons. ([41af75d](https://github.com/theexperiencecompany/gaia/commit/41af75d73bc55099ac3502619758061f2e53b72e))
- introduce OAuth endpoint and settings, update Gemini model, refactor constants and ChromaDB, and enhance workflow and memory management ([4de72d8](https://github.com/theexperiencecompany/gaia/commit/4de72d8608f9fe64a3478e848d35d5fb7f772c1d))
- **mobile:** integrate WorkOS authentication and update app layout ([#382](https://github.com/theexperiencecompany/gaia/issues/382)) ([31dfb2a](https://github.com/theexperiencecompany/gaia/commit/31dfb2ad5286e5b5ed553d299bb54924373e0eb3))
- **mobile:** Setup NativeWindCSS and reusable components ([#380](https://github.com/theexperiencecompany/gaia/issues/380)) ([80d995e](https://github.com/theexperiencecompany/gaia/commit/80d995ef423773e31530fa8fe6178a39db1fde78))
- Setup a monorepo with apps/ directory structure using NX ([#369](https://github.com/theexperiencecompany/gaia/issues/369)) ([230ecb9](https://github.com/theexperiencecompany/gaia/commit/230ecb9611b4fbc16b676010aa831c1a38d0f71e))

### Bug Fixes

- handle extra recipients in gmail_compose_before_hook and add type ignore for plugins ([26edde0](https://github.com/theexperiencecompany/gaia/commit/26edde050b4ea324bb86cf2248bb69ae067dfe12))
- standardize quotes in pnpm-workspace.yaml for consistency and formatting ([fd10238](https://github.com/theexperiencecompany/gaia/commit/fd102387491d1747b55968d1648a0ae1a15f3dd9))

### Miscellaneous Chores

- release 0.5.1 ([a011469](https://github.com/theexperiencecompany/gaia/commit/a011469403974c3e0dc3e19fb39a6c6e8e6e9647))

## 0.10.1 (2025-11-22)

## What's Changed

- fix: Allow sending messages with file uploads and improve tool hashing + batch processing by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/346

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.10.0...v0.10.1

## 0.10.0 (2025-11-22)

## What's Changed

- refactor(ui): Updated pricing bento cards with new labels and feature sets by @darsh145 in https://github.com/theexperiencecompany/gaia/pull/329
- fix: pricing page issues and payment issues by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/337
- fix: integrate Mem0 v2 API and overhaul memory service & onboarding fixes by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/339
- fix: memory issues related to mem0 by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/340
- feat: enhance subscription settings UI and add new subscription illustration by @darsh145 in https://github.com/theexperiencecompany/gaia/pull/342
- fix: fixed weird message behaviour with indexdb by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/341
- chore: added integration tools and enhanced security for redirect by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/343
- release: security fixes and dexie fixes by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/344

## New Contributors

- @darsh145 made their first contribution in https://github.com/theexperiencecompany/gaia/pull/329

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.9.1...v0.10.0

## 0.9.1 (2025-11-18)

## What's Changed

- fix: Remove dummy data from explore workflows, workflows ui improvements & minor bug fixes by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/328
- fix: gemini empty ai response by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/330
- feat: enhance ComparisonTable with integration props and improve layout by @SahilSoni27 in https://github.com/theexperiencecompany/gaia/pull/332
- release: v0.9.1 by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/333
- fix: checkpointer posgresql issue by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/335

## New Contributors

- @SahilSoni27 made their first contribution in https://github.com/theexperiencecompany/gaia/pull/332

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.9.0...v0.9.1

## 0.9.0 (2025-11-17)

## What's Changed

- fix: update integration identifiers for Google services to use lowerc… by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/317
- fix: Bug fixes and production stability improvements by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/321
- fix: Reddit tool improvements by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/322
- release: v0.8.2 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/325

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.8.1...v0.9.0

## 0.8.1 (2025-11-14)

## What's Changed

- chore: add pre-commit tasks, small cleanups, and typing fix by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/300
- ci(workflow): switch to reusable workflow_call for build and deploy by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/302
- ci(workflows): multiple github actions improvements by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/303
- chore: remove uv.lock from git ignore by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/304
- ci(tooling): migrate to prek and fix pre commit issues by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/305
- ci(workflows): always auto-commit ESLint/prek fixes and simplify git push by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/306
- ci(workflows): push prek auto-fixes back to PR branch by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/307
- ci(workflows): cache pnpm for frontend and limit prek auto-commit to PRs by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/308
- ci(workflows): always auto-commit prek fixes by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/309
- ci(workflows): add concurrency to trigger-build job to prevent overlapping branch builds by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/310
- ci(workflows): remove global and trigger-build concurrency controls by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/311
- ci(workflows): upgrade setup-gcloud to v3 and standardize docker/login-action to v3 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/312
- ci(workflows): pin docker/setup-buildx-action to v3 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/313
- ci(workflows): discard local changes on GCP VM before pulling latest code by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/314

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.8.0...v0.8.1

## 0.8.0 (2025-11-14)

## What's Changed

- chore(dx): Setup mise as a task runner for better DX and mprocs to run multiple tasks in a single terminal window by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/288
- feat(ui): added ui to let users connect to intended integration in chat screen by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/290
- fix: fixed token issue in google docs tool by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/291
- chore: Added 2 new Tool calling blogs by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/295
- release: v0.7.1 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/296
- chore(release-please): remove group-pull-request-title-pattern by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/298

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.7.0...v0.8.0

## 0.7.0 (2025-11-11)

## What's Changed

- fix: Dexie fetching uses batch syncing & sidebar state updation by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/276
- release: v0.6.1-beta by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/280
- release: v0.6.1-beta by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/282
- chore: release by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/283
- feat: Posthog analytics setup and integrations page by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/284
- feat: added more integrations eg: github, linear, slack etc. by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/271
- release: v0.7.0-beta by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/285
- chore(release): add fallback release-please config and update workflow by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/286

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.6.0...v0.7.0

## 0.6.1 (2025-11-07)

## What's Changed

- fix: Dexie fetching uses batch syncing & sidebar state updation by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/276
- release: v0.6.1-beta by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/280
- release: v0.6.1-beta by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/282

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.6.0...v0.6.1

## [0.6.0](https://github.com/theexperiencecompany/gaia/compare/v0.5.1...v0.6.0) (2025-11-07)

### Features

- add menu accordion state management to UI store ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- add menu accordion state management to UI store ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- Better Web Search & Webpage Fetch ([#256](https://github.com/theexperiencecompany/gaia/issues/256)) ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- enhance SidebarTopButtons with accordion for menu items ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- enhance SidebarTopButtons with accordion for menu items ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- improved caching decorators with type-safe model support ([#232](https://github.com/theexperiencecompany/gaia/issues/232)) ([813b631](https://github.com/theexperiencecompany/gaia/commit/813b6311b1a6edeb92c24465c8943a995278ae74))
- Minor onboarding & memory improvements ([#251](https://github.com/theexperiencecompany/gaia/issues/251)) ([9c3da0e](https://github.com/theexperiencecompany/gaia/commit/9c3da0e7bc38df99f8d6cef4e060ded169510682))
- More ai calendar stuff ([#275](https://github.com/theexperiencecompany/gaia/issues/275)) ([46cfc1b](https://github.com/theexperiencecompany/gaia/commit/46cfc1b98d26090cdb2e19dc3de0441157663e6e))
- New calendar page & updated tools ([#265](https://github.com/theexperiencecompany/gaia/issues/265)) ([5fe18b3](https://github.com/theexperiencecompany/gaia/commit/5fe18b3dedfdf2f99dd31aa42c6ec5918fac9841))
- Replace web search from deprecated bing API with Tavily & replace manual playwright fetching with firecrawl ([#254](https://github.com/theexperiencecompany/gaia/issues/254)) ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- Separate Public workflows page with programmatic SEO ([#266](https://github.com/theexperiencecompany/gaia/issues/266)) ([2874591](https://github.com/theexperiencecompany/gaia/commit/287459150787ffd14159177cf8c83f27a507b385))
- speed up follow-up actions by streaming in background ([#242](https://github.com/theexperiencecompany/gaia/issues/242)) ([e94ed6c](https://github.com/theexperiencecompany/gaia/commit/e94ed6cff4194f92f3cdc1263219e2f679fd352e))
- sub-graph system implemented ([#259](https://github.com/theexperiencecompany/gaia/issues/259)) ([f2d362d](https://github.com/theexperiencecompany/gaia/commit/f2d362d086d7f59784f972d27f6075f6ad54a366))
- update dependencies for firecrawl and tavily ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- update dependencies for firecrawl and tavily ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- update OAuth and model configurations to use local icon assets ([#239](https://github.com/theexperiencecompany/gaia/issues/239)) ([79bdab9](https://github.com/theexperiencecompany/gaia/commit/79bdab93d38d2d1eef88f9b12930d43f301d4591))

### Bug Fixes

- Calendar Events & Mails not fetching on Chat Page ([#243](https://github.com/theexperiencecompany/gaia/issues/243)) ([5a861fa](https://github.com/theexperiencecompany/gaia/commit/5a861fa3de490a52fba74fe5710c058ff1676834))
- correct metadata key from 'silence' to 'silent' in execute_graph_streaming function ([f54ceb3](https://github.com/theexperiencecompany/gaia/commit/f54ceb3a6f72473f9bdf24bb4e17fa81184ef8bc))
- Don't install uvloop on Windows ([#249](https://github.com/theexperiencecompany/gaia/issues/249)) ([c0f4cb4](https://github.com/theexperiencecompany/gaia/commit/c0f4cb4e86ed3877b6774c126a152bca4a056c19))

### Documentation

- update docs for the new infisical setup ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- update docs for the new infisical setup ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
