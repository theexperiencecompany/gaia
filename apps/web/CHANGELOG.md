# Changelog

## [0.30.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.29.0...web-v0.30.0) (2027-01-02)


### Features

* **api:** stop anything GAIA is running, from any chat ([#2776](https://github.com/theexperiencecompany/gaia/issues/2776)) ([0f8d0a0](https://github.com/theexperiencecompany/gaia/commit/0f8d0a036673d1aa8639b891ceb1ccaeee40e385))
* **auth:** GAIA's own login card on the web, shared with the desktop app ([#2771](https://github.com/theexperiencecompany/gaia/issues/2771)) ([5ffafdd](https://github.com/theexperiencecompany/gaia/commit/5ffafdd6c962d66550ad73e16af441e5227e3d25))
* **auth:** GAIA's own login page is the login page, and shows its buttons at once ([#2796](https://github.com/theexperiencecompany/gaia/issues/2796)) ([c396d05](https://github.com/theexperiencecompany/gaia/commit/c396d0563cb38c5feee32e7a726c664f0b482cab))
* **bots:** a Slack or Discord account is linked by the person who started it ([#2589](https://github.com/theexperiencecompany/gaia/issues/2589)) ([7f8954e](https://github.com/theexperiencecompany/gaia/commit/7f8954e9bf28f79e50a3b2db3f6f2c4be4839341))
* **briefs:** say what changed since yesterday; a long line never costs the brief ([#2317](https://github.com/theexperiencecompany/gaia/issues/2317)) ([53829db](https://github.com/theexperiencecompany/gaia/commit/53829dba4a2b9707ab31c77a6a5acee39507cb28))
* **briefs:** say what changed since yesterday; a long line never costs the brief ([#2317](https://github.com/theexperiencecompany/gaia/issues/2317)) ([53829db](https://github.com/theexperiencecompany/gaia/commit/53829dba4a2b9707ab31c77a6a5acee39507cb28))
* **browser:** the live view works like a real browser, and pasting never crosses users ([#2812](https://github.com/theexperiencecompany/gaia/issues/2812)) ([92bb9ba](https://github.com/theexperiencecompany/gaia/commit/92bb9ba3f1da6c6d90e4ca844d26e3a57396ad19))
* **chat:** bash tool calls show their program's logo and mark failures by exit code ([#2028](https://github.com/theexperiencecompany/gaia/issues/2028)) ([2cd81be](https://github.com/theexperiencecompany/gaia/commit/2cd81be4af821f66a37b762b9d6a8f35e0607596))
* **chat:** GAIA goes undercover in a temporary chat ([#3048](https://github.com/theexperiencecompany/gaia/issues/3048)) ([67c6ac7](https://github.com/theexperiencecompany/gaia/commit/67c6ac705752c781e3297da59226acfe09745915))
* **chat:** temporary chats GAIA never learns from and deletes when they end ([#2946](https://github.com/theexperiencecompany/gaia/issues/2946)) ([eb392fe](https://github.com/theexperiencecompany/gaia/commit/eb392fe51113120eb6791a2c2fb94bafbf3026a5))
* **connectors:** connect any CLI, REST API or SDK as an integration, on Cloud and self-host ([#2036](https://github.com/theexperiencecompany/gaia/issues/2036)) ([d297804](https://github.com/theexperiencecompany/gaia/commit/d29780420b17fa3169cb9e21fa4a3423097013cd))
* **desktop:** choosing your own server happens on GAIA's sign-in card ([#2797](https://github.com/theexperiencecompany/gaia/issues/2797)) ([5bd070c](https://github.com/theexperiencecompany/gaia/commit/5bd070cfa4093add5683fc3e0931342de0d31f11))
* **desktop:** connecting an app goes through GAIA's own connect page ([#2585](https://github.com/theexperiencecompany/gaia/issues/2585)) ([8dea40c](https://github.com/theexperiencecompany/gaia/commit/8dea40cee21907e542af70a429fb8539b858d94f))
* **desktop:** GAIA introduces itself on a Mac, and signs people in itself ([#2758](https://github.com/theexperiencecompany/gaia/issues/2758)) ([bb5d55c](https://github.com/theexperiencecompany/gaia/commit/bb5d55c47304a356f8d72b0801dbab42c82c65a5))
* **email:** count the visits each kind of email brings back ([#2769](https://github.com/theexperiencecompany/gaia/issues/2769)) ([c738c55](https://github.com/theexperiencecompany/gaia/commit/c738c55b0162d692dd48f0c7039fcf32f477fb8d))
* **email:** every email is retried and sent once, through Resend or Cloudflare ([#2745](https://github.com/theexperiencecompany/gaia/issues/2745)) ([93c8e31](https://github.com/theexperiencecompany/gaia/commit/93c8e31b6d1f0c9b86d008c680153a838021cd09))
* **email:** news and offers have their own switch ([#2801](https://github.com/theexperiencecompany/gaia/issues/2801)) ([3b31e4b](https://github.com/theexperiencecompany/gaia/commit/3b31e4bd73ddb19207072d33a037e8c2df02b046))
* **email:** people choose which emails they get ([#2762](https://github.com/theexperiencecompany/gaia/issues/2762)) ([2de1ac9](https://github.com/theexperiencecompany/gaia/commit/2de1ac9595c99c8bca5e3d3fd4014b7861bee7c9))
* **hil:** asks are written from facts and sent right away; a reply answers what it was asked ([#2330](https://github.com/theexperiencecompany/gaia/issues/2330)) ([0376d4f](https://github.com/theexperiencecompany/gaia/commit/0376d4f7785a33b60898b30e69f77f07e64904e3))
* **integrations:** a connection is finished by the person who started it ([#2578](https://github.com/theexperiencecompany/gaia/issues/2578)) ([a7fd24c](https://github.com/theexperiencecompany/gaia/commit/a7fd24cc57a23b3853d9e5ff393c47a3197c74d0))
* **integrations:** about 2,000 more Composio apps, each in its own category with a plain description ([#2905](https://github.com/theexperiencecompany/gaia/issues/2905)) ([279bd3f](https://github.com/theexperiencecompany/gaia/commit/279bd3f592bd20680fd9869263a15a65af3bb9d3))
* **integrations:** one marketplace, with published apps in it, reviewed for safety ([#3054](https://github.com/theexperiencecompany/gaia/issues/3054)) ([0231e47](https://github.com/theexperiencecompany/gaia/commit/0231e4795dc5508d4559229b86de2b4ff852a8ac))
* **integrations:** your apps on one page, a marketplace of category panels, in the app too ([#2903](https://github.com/theexperiencecompany/gaia/issues/2903)) ([3ca0752](https://github.com/theexperiencecompany/gaia/commit/3ca0752b694aa1e04116f1892367896602bd7ab7))
* **marketplace:** a written page for 2,947 apps, open to search, stored once per release ([#2930](https://github.com/theexperiencecompany/gaia/issues/2930)) ([ac59474](https://github.com/theexperiencecompany/gaia/commit/ac59474cf2ce65d8d43d3d9d9c73837321009658))
* **marketplace:** each app page links similar apps, matched by what they do ([#3039](https://github.com/theexperiencecompany/gaia/issues/3039)) ([1dc08a6](https://github.com/theexperiencecompany/gaia/commit/1dc08a6cb2443801785c57eaed162a7277dd8f75))
* **marketplace:** the public marketplace lists every app, each with its own page ([#2914](https://github.com/theexperiencecompany/gaia/issues/2914)) ([577e331](https://github.com/theexperiencecompany/gaia/commit/577e331d77b767abced010c5c06e49f0ca36ddbf))
* **memory:** bring memories over from ChatGPT and Claude ([#2920](https://github.com/theexperiencecompany/gaia/issues/2920)) ([a0c56ae](https://github.com/theexperiencecompany/gaia/commit/a0c56ae35b03a94723078eb4bd54640f926d75fa))
* **mobile:** GAIA gets to know a new person on the phone ([#2596](https://github.com/theexperiencecompany/gaia/issues/2596)) ([2bec0cf](https://github.com/theexperiencecompany/gaia/commit/2bec0cfda59ece31d801fb106b62c72cab470732))
* **mobile:** GAIA is in the chat, and a new chat opens on what matters now ([#2809](https://github.com/theexperiencecompany/gaia/issues/2809)) ([806b274](https://github.com/theexperiencecompany/gaia/commit/806b2742f0cdc8792f16def929c171e7f27e4fb4))
* **mobile:** GAIA moves on the phone, and people can dress it ([#2805](https://github.com/theexperiencecompany/gaia/issues/2805)) ([589d4ee](https://github.com/theexperiencecompany/gaia/commit/589d4eed68c7cc630b923c4331a664561c50d58b))
* **mobile:** GAIA's art and its catalogue of looks, one for every app ([#2804](https://github.com/theexperiencecompany/gaia/issues/2804)) ([f89581f](https://github.com/theexperiencecompany/gaia/commit/f89581f47bdb4c5608a574e7ca8b55d8e8d20d73))
* **mobile:** light mode on every screen, with a Theme choice in Settings ([#2830](https://github.com/theexperiencecompany/gaia/issues/2830)) ([f06295f](https://github.com/theexperiencecompany/gaia/commit/f06295f09ea4efe1ace1043a78fd3baea7698ef6))
* **mobile:** rebuild the phone app on the web app's shared chat and cards ([#2507](https://github.com/theexperiencecompany/gaia/issues/2507)) ([bdeab84](https://github.com/theexperiencecompany/gaia/commit/bdeab842d7b77690f309ce7bac3e5b3d1e256fe1))
* **mobile:** the phone receives GAIA's notifications and opens what they are about ([#2609](https://github.com/theexperiencecompany/gaia/issues/2609)) ([334f40c](https://github.com/theexperiencecompany/gaia/commit/334f40cf5ce3e8814a9fdf7738ddb9e98c1bd5ca))
* **mobile:** the phone shows your plan, and a message without Pro is not lost ([#2699](https://github.com/theexperiencecompany/gaia/issues/2699)) ([609c57d](https://github.com/theexperiencecompany/gaia/commit/609c57d1252835a49652c01747a5c5104cf922ef))
* **notifications:** the phone is one of the places GAIA messages you, never an extra copy ([#2595](https://github.com/theexperiencecompany/gaia/issues/2595)) ([4a59c85](https://github.com/theexperiencecompany/gaia/commit/4a59c854e386c568d29e7caee438c15a06249599))
* **notifications:** the phone rings for a chat only while nobody has read it ([#2606](https://github.com/theexperiencecompany/gaia/issues/2606)) ([caf6ad9](https://github.com/theexperiencecompany/gaia/commit/caf6ad9c057f623b7490a01c19bdd77a30356123))
* **nurture:** two recovery emails for people who never paid ([#2707](https://github.com/theexperiencecompany/gaia/issues/2707)) ([1fe82e6](https://github.com/theexperiencecompany/gaia/commit/1fe82e6733434d4c4e7b28e5aac7fd37fb6b6889))
* **onboarding:** the phone is counted as the phone, and progress follows the account ([#2592](https://github.com/theexperiencecompany/gaia/issues/2592)) ([50baee4](https://github.com/theexperiencecompany/gaia/commit/50baee429eafd8e5ee33f46fd9939de56256c2c0))
* **payments:** Pro can be bought through Apple ([#2624](https://github.com/theexperiencecompany/gaia/issues/2624)) ([1097203](https://github.com/theexperiencecompany/gaia/commit/109720317600b43b91550e4cd154f90f4634dd49))
* **scouts:** every app is ok, quiet, signed out, not shared, broken or down; broken reads relearn the same morning ([#2352](https://github.com/theexperiencecompany/gaia/issues/2352)) ([e33d389](https://github.com/theexperiencecompany/gaia/commit/e33d389b356547d46f9d7de4ed36bdac5325e68e))
* **scouts:** every app is ok, quiet, signed out, not shared, broken or down; broken reads relearn the same morning ([#2352](https://github.com/theexperiencecompany/gaia/issues/2352)) ([e33d389](https://github.com/theexperiencecompany/gaia/commit/e33d389b356547d46f9d7de4ed36bdac5325e68e))
* **settings:** scan a QR code to connect Telegram, WhatsApp and iMessage ([#2924](https://github.com/theexperiencecompany/gaia/issues/2924)) ([ba3815c](https://github.com/theexperiencecompany/gaia/commit/ba3815c1e9568c98b1a019ac1c2062777aad403b))
* **web:** GAIA draws itself while a page loads ([#2842](https://github.com/theexperiencecompany/gaia/issues/2842)) ([a09575d](https://github.com/theexperiencecompany/gaia/commit/a09575d67a11b4f31dc1da2ef2cc2b3f012de592))
* **web:** light mode, on colours named by their job ([#2492](https://github.com/theexperiencecompany/gaia/issues/2492)) ([4487de1](https://github.com/theexperiencecompany/gaia/commit/4487de1c8549d904387aab9acf865c23124ae276))
* **web:** make GAIA your own in onboarding and in settings ([#2843](https://github.com/theexperiencecompany/gaia/issues/2843)) ([479d0d1](https://github.com/theexperiencecompany/gaia/commit/479d0d116d1fa3f22c747afe20c631862e2e213a))
* **web:** new link preview image and readme header ([#2864](https://github.com/theexperiencecompany/gaia/issues/2864)) ([fae0e48](https://github.com/theexperiencecompany/gaia/commit/fae0e48f0745a2219cb4a6c2ceda641bd8115489))
* **web:** new website with GAIA the mascot, one button look and one empty screen ([#2840](https://github.com/theexperiencecompany/gaia/issues/2840)) ([f99c64d](https://github.com/theexperiencecompany/gaia/commit/f99c64d0f21457185af9a10bc218f7bff5834279))
* **web:** people can delete their account from Settings, and restore it ([#2661](https://github.com/theexperiencecompany/gaia/issues/2661)) ([3a6a9d6](https://github.com/theexperiencecompany/gaia/commit/3a6a9d6a0dfce6935d853e51b30ded968fedefb0))
* **web:** sign-in and redirect screens use the blue gradient ([#2702](https://github.com/theexperiencecompany/gaia/issues/2702)) ([e9a59b7](https://github.com/theexperiencecompany/gaia/commit/e9a59b7f1685067f9d6fffd66ac7f5736f3b5904))
* **web:** someone who bought Pro through Apple sees who charges them ([#2698](https://github.com/theexperiencecompany/gaia/issues/2698)) ([304b9b2](https://github.com/theexperiencecompany/gaia/commit/304b9b2908a9039f89be3706d6cd9e0b6f31968f))
* **web:** the GAIA on every page is alive, and the homepage's last section has moods ([#2872](https://github.com/theexperiencecompany/gaia/issues/2872)) ([bb5d792](https://github.com/theexperiencecompany/gaia/commit/bb5d7922afa8993ccd80365bd27cef399e05b832))
* **web:** the user's own GAIA lives in web chat ([#2869](https://github.com/theexperiencecompany/gaia/issues/2869)) ([5aa357d](https://github.com/theexperiencecompany/gaia/commit/5aa357df9f52b9ceabd380d09374ee74652ab5dd))


### Bug Fixes

* **api:** public pages, logs and Discord cards show only what they need to ([#3027](https://github.com/theexperiencecompany/gaia/issues/3027)) ([c44c409](https://github.com/theexperiencecompany/gaia/commit/c44c409b51e4ada79562b65833b1029bdf795f26))
* **approvals:** send means send, GAIA takes your word, and an email shows once ([#3050](https://github.com/theexperiencecompany/gaia/issues/3050)) ([e53290c](https://github.com/theexperiencecompany/gaia/commit/e53290c96b14468ddd314146ae0e21e4fdbb1d8c))
* apps get a tool's data instead of [object Object], and a long unclosed code block no longer slows a bot ([795b651](https://github.com/theexperiencecompany/gaia/commit/795b65122823b288205a74c636b43e36fe458301))
* apps in chat get their tool's data, and an unclosed code block no longer stalls a bot ([#2736](https://github.com/theexperiencecompany/gaia/issues/2736)) ([795b651](https://github.com/theexperiencecompany/gaia/commit/795b65122823b288205a74c636b43e36fe458301))
* **auth:** check who finishes a connection, link or first signup ([#3030](https://github.com/theexperiencecompany/gaia/issues/3030)) ([26b54f1](https://github.com/theexperiencecompany/gaia/commit/26b54f1d970119de4ad1f3c9648a6eec31b27e7f))
* **auth:** sign-ins, pairing links and shared keys act only for their owner ([#2956](https://github.com/theexperiencecompany/gaia/issues/2956)) ([799aa28](https://github.com/theexperiencecompany/gaia/commit/799aa2803591b35cbb0c0c2f206cb1feb48cf8e9))
* **auth:** signing in never shows a spinner ([#2834](https://github.com/theexperiencecompany/gaia/issues/2834)) ([e82631d](https://github.com/theexperiencecompany/gaia/commit/e82631d119454a9557c54d0059e7033ccaf29638))
* **auth:** the sign-in card wears GAIA's own typeface again ([#2856](https://github.com/theexperiencecompany/gaia/issues/2856)) ([08eca3b](https://github.com/theexperiencecompany/gaia/commit/08eca3ba46780f974d8807c04d60bb2165028eaa))
* **billing:** GAIA stops saying there is a free plan ([#2598](https://github.com/theexperiencecompany/gaia/issues/2598)) ([bea2b0e](https://github.com/theexperiencecompany/gaia/commit/bea2b0e96407c6fbfaf3becfbfc1b503299f8a6a))
* **blog:** give the new harness post cover its own file name ([#3148](https://github.com/theexperiencecompany/gaia/issues/3148)) ([7193ce9](https://github.com/theexperiencecompany/gaia/commit/7193ce982fef8fd54e595457a462601b9295f214))
* **bots:** a very long blank run no longer freezes the bot ([#2681](https://github.com/theexperiencecompany/gaia/issues/2681)) ([fe930c3](https://github.com/theexperiencecompany/gaia/commit/fe930c3a758959b45d68ccef733abe0c8f8fa6b2))
* **briefing:** the picture of a brief opens after its preview was seen ([#3120](https://github.com/theexperiencecompany/gaia/issues/3120)) ([b876cad](https://github.com/theexperiencecompany/gaia/commit/b876cadd48e9cc74fb217122cca8f2581836621a))
* **browser:** Continue with Google opens every time, and typing reaches the live page ([#3122](https://github.com/theexperiencecompany/gaia/issues/3122)) ([2669237](https://github.com/theexperiencecompany/gaia/commit/266923760cbe1f3a71c10ef2d3136115109c5e31))
* **browser:** the live page feels like a phone page, and an expired link can be reopened ([#2717](https://github.com/theexperiencecompany/gaia/issues/2717)) ([baa2561](https://github.com/theexperiencecompany/gaia/commit/baa2561b24749b2ad31ec2311832f7eb2e16ca53))
* **ci:** a commit regenerates and stages the web area stylesheets when a source change moves their import graph ([e8937bc](https://github.com/theexperiencecompany/gaia/commit/e8937bc65af85cad66a16ec4006d0c85313d8219))
* **ci:** a commit regenerates the web area stylesheets when a source change moves their import graph ([#2018](https://github.com/theexperiencecompany/gaia/issues/2018)) ([e8937bc](https://github.com/theexperiencecompany/gaia/commit/e8937bc65af85cad66a16ec4006d0c85313d8219))
* **deps:** bump axios, es-toolkit and domutils past three security advisories ([#2527](https://github.com/theexperiencecompany/gaia/issues/2527)) ([bb15fe4](https://github.com/theexperiencecompany/gaia/commit/bb15fe4d0d79b6adb4fabf1fa8ddc4ac5eb5723c))
* **desktop:** a GitHub rate limit no longer toasts "Server error" on page loads ([#2022](https://github.com/theexperiencecompany/gaia/issues/2022)) ([90fcdf0](https://github.com/theexperiencecompany/gaia/commit/90fcdf0bbed90df40e02d8f148c170566e515f46))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **drafts:** GAIA shows the draft it made, opens it from a button, and never re-fetches it ([#2331](https://github.com/theexperiencecompany/gaia/issues/2331)) ([a88c241](https://github.com/theexperiencecompany/gaia/commit/a88c2414092eeb1b9ce912ada24b5d3a0e1da730))
* **e2e:** send screenshots as images, replay by default and cap model spend ([#2485](https://github.com/theexperiencecompany/gaia/issues/2485)) ([80f58b3](https://github.com/theexperiencecompany/gaia/commit/80f58b363b25afdfa6bd3e7ef03b1b73c74c657b))
* **hil:** approvals name everyone an action reaches, and unlisted tools ask first ([#3034](https://github.com/theexperiencecompany/gaia/issues/3034)) ([02f6589](https://github.com/theexperiencecompany/gaia/commit/02f65893776ebb1d561301851d587fa7e3769fcc))
* iMessage numbers, long captions, IPv6 files and composer shortcuts ([#2542](https://github.com/theexperiencecompany/gaia/issues/2542)) ([d065db5](https://github.com/theexperiencecompany/gaia/commit/d065db5f3c0be4ae5f4a2c88bfb821d58535f2be))
* **mail:** a theme change while a mail loads does not crash the chat ([#3130](https://github.com/theexperiencecompany/gaia/issues/3130)) ([6b7ea93](https://github.com/theexperiencecompany/gaia/commit/6b7ea9338d921761b7e7ce07864e5b521b099b5b))
* **marketplace:** app pages stop overloading the API, and built-in apps stay in search ([#3016](https://github.com/theexperiencecompany/gaia/issues/3016)) ([0618ece](https://github.com/theexperiencecompany/gaia/commit/0618ece876b9d9c65982508d23e83eca56fb903c))
* **mcp:** a connected server can only act and sign in as itself ([#2945](https://github.com/theexperiencecompany/gaia/issues/2945)) ([d453265](https://github.com/theexperiencecompany/gaia/commit/d4532654be615ba1275401489d3ad022b7013ee4))
* **memory:** imports run in the background and no longer fail on old memories ([#2983](https://github.com/theexperiencecompany/gaia/issues/2983)) ([7111614](https://github.com/theexperiencecompany/gaia/commit/711161481b14ac8b7da6f0829c215906a3c5787e))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **messages:** fixed events send fixed text, varied ones GAIA writes from facts; no titles in chats ([#2329](https://github.com/theexperiencecompany/gaia/issues/2329)) ([d131606](https://github.com/theexperiencecompany/gaia/commit/d131606fcb2ec3cdf2cf597f0d021a286a314973))
* **mobile:** signing out or unlinking a phone ends its session and its pushes ([#2576](https://github.com/theexperiencecompany/gaia/issues/2576)) ([ba75d6c](https://github.com/theexperiencecompany/gaia/commit/ba75d6ccc70e48a738d11ed46552197968921332))
* **security:** close an internal-network hole, and clear what fails the SonarCloud gate ([#2628](https://github.com/theexperiencecompany/gaia/issues/2628)) ([5048dbe](https://github.com/theexperiencecompany/gaia/commit/5048dbe50f0d43ed4d99796a8920a39e5a472f26))
* **seo:** comparison pages repeat words less, and five broken translations are whole ([#3115](https://github.com/theexperiencecompany/gaia/issues/3115)) ([06c664e](https://github.com/theexperiencecompany/gaia/commit/06c664eb62f02a6966ee9cdb5661287d70fda9d9))
* **seo:** every rival page matches what the product does today, plus pages for Muse, Claude Duet and Grok Bot ([#2763](https://github.com/theexperiencecompany/gaia/issues/2763)) ([3872caf](https://github.com/theexperiencecompany/gaia/commit/3872cafa1c2b7f4fda3e02229e50e3e1dedb1535))
* **seo:** translated rival pages are translated all the way down ([#2795](https://github.com/theexperiencecompany/gaia/issues/2795)) ([77b82fd](https://github.com/theexperiencecompany/gaia/commit/77b82fd093e6e1f95277421cf64c1c229445a7c8))
* skills survive the cache, old memories expire again, and link previews load in batches ([#2728](https://github.com/theexperiencecompany/gaia/issues/2728)) ([8cc8e1a](https://github.com/theexperiencecompany/gaia/commit/8cc8e1abade889e3c6809d9b9a6e9073f9f0ba11))
* **todos:** a tracked todo's activity log records facts, and the app shows each by its label ([#2332](https://github.com/theexperiencecompany/gaia/issues/2332)) ([0a5f693](https://github.com/theexperiencecompany/gaia/commit/0a5f693d17d3fed0470f49773522cb8fc0be13ea))
* **todos:** a tracked todo's activity log records facts, and the app shows each by its label ([#2332](https://github.com/theexperiencecompany/gaia/issues/2332)) ([0a5f693](https://github.com/theexperiencecompany/gaia/commit/0a5f693d17d3fed0470f49773522cb8fc0be13ea))
* **web:** a build without the API token stops using up its address's API limit ([#2852](https://github.com/theexperiencecompany/gaia/issues/2852)) ([98ede10](https://github.com/theexperiencecompany/gaia/commit/98ede105d3f948ee1d4f19cef9d3f8b29507a0c6))
* **web:** a cached site build is not reused across having and lacking the API token ([#2853](https://github.com/theexperiencecompany/gaia/issues/2853)) ([7e0ec60](https://github.com/theexperiencecompany/gaia/commit/7e0ec609bd59aab7ef74b9c6dce0ba763fcf7e75))
* **web:** a failed payment leads to the page where it can be fixed ([#2597](https://github.com/theexperiencecompany/gaia/issues/2597)) ([bc0a61d](https://github.com/theexperiencecompany/gaia/commit/bc0a61d1f34a0c342013694d9dc091986b85c79a))
* **web:** a link that connects an app does it once, not again after each sign-in ([ce31261](https://github.com/theexperiencecompany/gaia/commit/ce31261baed215f1ec203b503a3e13a5623b164e))
* **web:** a link that connects an app starts the sign-in once ([#3119](https://github.com/theexperiencecompany/gaia/issues/3119)) ([ce31261](https://github.com/theexperiencecompany/gaia/commit/ce31261baed215f1ec203b503a3e13a5623b164e))
* **web:** a PDF shows in the file panel ([#3128](https://github.com/theexperiencecompany/gaia/issues/3128)) ([d8d88d4](https://github.com/theexperiencecompany/gaia/commit/d8d88d445ae4166bd710f31001a7088e7a14d832))
* **web:** a raised QR pop-up, more apps that bounce, a cleaner footer and shorter bot lines ([#2860](https://github.com/theexperiencecompany/gaia/issues/2860)) ([e97bfc3](https://github.com/theexperiencecompany/gaia/commit/e97bfc395c61ed43caf78af4878f40673a75538a))
* **web:** a rate-limited or restarting API no longer fails the web build ([#2519](https://github.com/theexperiencecompany/gaia/issues/2519)) ([172910f](https://github.com/theexperiencecompany/gaia/commit/172910f9182c013609e47752cc90a560dccee0f3))
* **web:** a request nobody asked for no longer pops an error ([#2560](https://github.com/theexperiencecompany/gaia/issues/2560)) ([077932b](https://github.com/theexperiencecompany/gaia/commit/077932b21c6bcadc7230c0041c90b457616226ab))
* **web:** a tab opened before a deploy keeps loading its files ([#2523](https://github.com/theexperiencecompany/gaia/issues/2523)) ([04c4552](https://github.com/theexperiencecompany/gaia/commit/04c45523f189eadd502dd21149553b4a35a864cf))
* **web:** dates stay on their day and an ended session leaves nothing behind ([#2538](https://github.com/theexperiencecompany/gaia/issues/2538)) ([a0fd94d](https://github.com/theexperiencecompany/gaia/commit/a0fd94df9fab1a6a8e34a928bdedfef3e38e3003))
* **web:** get the pricing page back under its size limit so master deploys ([#3116](https://github.com/theexperiencecompany/gaia/issues/3116)) ([67d5aac](https://github.com/theexperiencecompany/gaia/commit/67d5aac6fcc01a065d23b4a38efabddece57635b))
* **web:** keep the image size list out of the pricing page ([67d5aac](https://github.com/theexperiencecompany/gaia/commit/67d5aac6fcc01a065d23b4a38efabddece57635b))
* **web:** link previews read a shared page's tags again ([#2889](https://github.com/theexperiencecompany/gaia/issues/2889)) ([34af093](https://github.com/theexperiencecompany/gaia/commit/34af093681bc44480124e72f8b0cad7f54df9a3b))
* **web:** menus and pop-ups use HeroUI's default elevation, with no rim ([#3127](https://github.com/theexperiencecompany/gaia/issues/3127)) ([d26de3f](https://github.com/theexperiencecompany/gaia/commit/d26de3f185019c1c44304953997d7f0ffb3ab65f))
* **web:** on a phone, the Usage page no longer lays its switches over the words ([#2838](https://github.com/theexperiencecompany/gaia/issues/2838)) ([0bac6e0](https://github.com/theexperiencecompany/gaia/commit/0bac6e021149994b1a204b6aa0dac42ab8fbc4c0))
* **web:** outside content loads, opens and runs only after a click ([#3025](https://github.com/theexperiencecompany/gaia/issues/3025)) ([0eb6bea](https://github.com/theexperiencecompany/gaia/commit/0eb6bea84b54aaacd7f6918d9132d3bd93e3ffb5))
* **web:** public pages work for someone signed in without a plan or with an ended session ([#2940](https://github.com/theexperiencecompany/gaia/issues/2940)) ([024e893](https://github.com/theexperiencecompany/gaia/commit/024e89353a253f277164654adae62b74477e9439))
* **web:** six marketplace pages have a share picture again ([#2862](https://github.com/theexperiencecompany/gaia/issues/2862)) ([738f49b](https://github.com/theexperiencecompany/gaia/commit/738f49b6d2cfe39a863d5456ae77d20753680320))
* **web:** six marketplace pages have a share picture again, and comparison tables show their logos at once ([738f49b](https://github.com/theexperiencecompany/gaia/commit/738f49b6d2cfe39a863d5456ae77d20753680320))
* **web:** the logo is one picture, so light mode no longer loads it late ([#2742](https://github.com/theexperiencecompany/gaia/issues/2742)) ([a75fe20](https://github.com/theexperiencecompany/gaia/commit/a75fe20bf21d00a83427fdffccc773a5e990767a))
* **web:** the message box stays put when a new chat gets its first message ([#3159](https://github.com/theexperiencecompany/gaia/issues/3159)) ([27353e7](https://github.com/theexperiencecompany/gaia/commit/27353e7bd76a68e32af5eaf6e360b86421acbb33))
* **web:** three replaced pictures get new names, so nobody keeps seeing the old ones ([#2855](https://github.com/theexperiencecompany/gaia/issues/2855)) ([aab9381](https://github.com/theexperiencecompany/gaia/commit/aab9381dba50353c94eefa877c2d43596338254f))
* **web:** toasts show their text as written, not title-cased ([#2023](https://github.com/theexperiencecompany/gaia/issues/2023)) ([f018ce0](https://github.com/theexperiencecompany/gaia/commit/f018ce0a0dfd90943cd1a84cd0118220019ab04e))


### Performance Improvements

* **auth:** GAIA wakes up sooner on the login page ([#2824](https://github.com/theexperiencecompany/gaia/issues/2824)) ([f13c605](https://github.com/theexperiencecompany/gaia/commit/f13c6058e1e653a03dadec91dd9fff284602fa88))
* **auth:** GAIA's animation player is half the download ([#2827](https://github.com/theexperiencecompany/gaia/issues/2827)) ([0ae908e](https://github.com/theexperiencecompany/gaia/commit/0ae908e1d7da38a579347768af001f774dd84a68))
* **auth:** the login page downloads only its own code ([#2844](https://github.com/theexperiencecompany/gaia/issues/2844)) ([e20383c](https://github.com/theexperiencecompany/gaia/commit/e20383c3ba435d9f59c8e427fad24f78197d886d))
* **auth:** the login page is served saved, not rendered for every visit ([#2839](https://github.com/theexperiencecompany/gaia/issues/2839)) ([144965f](https://github.com/theexperiencecompany/gaia/commit/144965f5abaff4fe79d0ecbcfb008290c42ff700))
* **auth:** the sign-up page downloads only its own code ([#2854](https://github.com/theexperiencecompany/gaia/issues/2854)) ([ffa6fd6](https://github.com/theexperiencecompany/gaia/commit/ffa6fd6c47dd4226a5823c67b013beaf7344a529))
* **chat:** the component guide teaches only what a chat reply can draw ([#2667](https://github.com/theexperiencecompany/gaia/issues/2667)) ([4bd2e78](https://github.com/theexperiencecompany/gaia/commit/4bd2e78b36a2dad80a97c5e6e91983d05428bace))
* **ci:** auto-prune 10GB cache pool, lock baselines & ignores to org approval, sample non-deploy web prerenders ([f1e4fdd](https://github.com/theexperiencecompany/gaia/commit/f1e4fdd6a862b61d04e63e6fc8f820274085206b))
* **ci:** auto-prune cache pool, org-approval lock on baselines & ignores, sampled check web prerenders ([#3032](https://github.com/theexperiencecompany/gaia/issues/3032)) ([f1e4fdd](https://github.com/theexperiencecompany/gaia/commit/f1e4fdd6a862b61d04e63e6fc8f820274085206b))
* **ci:** cut PR, merge-queue and deploy wall time and ratchet speed budgets ([#2917](https://github.com/theexperiencecompany/gaia/issues/2917)) ([b9bd86d](https://github.com/theexperiencecompany/gaia/commit/b9bd86df15662ae37b1fdf283487b210b1038fe1))
* **ci:** every run starts sooner by installing only nx to plan it ([#2504](https://github.com/theexperiencecompany/gaia/issues/2504)) ([dcc94d7](https://github.com/theexperiencecompany/gaia/commit/dcc94d7407a6447d8965c31e3164c18c50e81e7f))
* **ci:** parallelize E2E, Postgres contract, bot, mutation, and pipeline verification lanes ([#2969](https://github.com/theexperiencecompany/gaia/issues/2969)) ([0ebee5e](https://github.com/theexperiencecompany/gaia/commit/0ebee5ec253b29021879396c4caeeb3edd86eb09))
* **ci:** prebuilt postgres:ci, omit reused jobs, shard web-screens, balance web-e2e-screen, and fix CI flakes ([#2921](https://github.com/theexperiencecompany/gaia/issues/2921)) ([279fb11](https://github.com/theexperiencecompany/gaia/commit/279fb117e0ef365e9c96146227f314009e00a2a2))
* **ci:** the longest test jobs run in smaller parts at the same time ([#2505](https://github.com/theexperiencecompany/gaia/issues/2505)) ([59ebfaf](https://github.com/theexperiencecompany/gaia/commit/59ebfaf454bec2dc632d86d6d58bdd8bb4891794))
* **ci:** the merge queue checks a change in about 6 minutes, not 9 ([#2566](https://github.com/theexperiencecompany/gaia/issues/2566)) ([d54fa12](https://github.com/theexperiencecompany/gaia/commit/d54fa1228c01da1152b0ba052579f9ee5522556b))
* **ci:** the screen check takes 5 minutes instead of 10 to 14 ([#2908](https://github.com/theexperiencecompany/gaia/issues/2908)) ([c999b79](https://github.com/theexperiencecompany/gaia/commit/c999b79eed0526602e31f290d73fd95a711522af))
* **ci:** tighter mutation sharding, isolated verify-ts, memoized worker CSS checks, 6 screen shards ([#2989](https://github.com/theexperiencecompany/gaia/issues/2989)) ([b4fd266](https://github.com/theexperiencecompany/gaia/commit/b4fd266b7fc469aa8a80df8d97c6df7d737772da))
* **dev:** a commit checks only the files it touches ([#2611](https://github.com/theexperiencecompany/gaia/issues/2611)) ([84503c4](https://github.com/theexperiencecompany/gaia/commit/84503c48549883e75d8d34b33c397c3900c2f6ec))
* **dev:** linting and commits take a third of the CPU ([#3017](https://github.com/theexperiencecompany/gaia/issues/3017)) ([4db630d](https://github.com/theexperiencecompany/gaia/commit/4db630d917e81b287c971c9c0d2a2d74747b3d81))
* **dev:** type-check, duplicate scan and custom lints use a half to a third of the memory ([#2739](https://github.com/theexperiencecompany/gaia/issues/2739)) ([f681796](https://github.com/theexperiencecompany/gaia/commit/f6817968013bfa0ecfa7fd80c889111fcd943395))
* **selfhost:** gaia up and its test finish sooner ([#2551](https://github.com/theexperiencecompany/gaia/issues/2551)) ([07c54f0](https://github.com/theexperiencecompany/gaia/commit/07c54f09ca58badc886597d653cc9281ae468125))
* **selfhost:** the first code run no longer waits, and a source build makes each image once ([#2593](https://github.com/theexperiencecompany/gaia/issues/2593)) ([8d0afd6](https://github.com/theexperiencecompany/gaia/commit/8d0afd6ced094d2eb885618ce1368e5743777c03))
* **web:** a deploy no longer empties the page cache ([#2550](https://github.com/theexperiencecompany/gaia/issues/2550)) ([2de3eb7](https://github.com/theexperiencecompany/gaia/commit/2de3eb72f5f97d8d1d16ffea607179298a53dd59))
* **web:** a full web test run takes 3 GB instead of 14 ([#2773](https://github.com/theexperiencecompany/gaia/issues/2773)) ([3cde858](https://github.com/theexperiencecompany/gaia/commit/3cde858724e29d34b478654b59fdef31305c45f0))
* **web:** app pages open on click instead of waiting for the server ([#2520](https://github.com/theexperiencecompany/gaia/issues/2520)) ([91d8530](https://github.com/theexperiencecompany/gaia/commit/91d8530efac73e378679b0bb5e98f4f8ab1b846d))
* **web:** client-only chat switches, Radix/cronstrue/fuse diet, and sub-200 MB dev idle RAM ([#3107](https://github.com/theexperiencecompany/gaia/issues/3107)) ([0357f94](https://github.com/theexperiencecompany/gaia/commit/0357f94a3b9b9b53b94dec596ecfa7dec6c1308d))
* **web:** GAIA shows with the page and comes alive as soon as it runs ([#2859](https://github.com/theexperiencecompany/gaia/issues/2859)) ([fdcc65b](https://github.com/theexperiencecompany/gaia/commit/fdcc65b86b0ea760d8d726dcf30d9471819dffb9))
* **web:** GAIA's player holds only what its animation uses ([#2875](https://github.com/theexperiencecompany/gaia/issues/2875)) ([9ecea1b](https://github.com/theexperiencecompany/gaia/commit/9ecea1beac4be9bafc5b3d16506f2a2e67efcc39))
* **web:** marketing pages stop asking the API for the built-in app list on every render ([#3029](https://github.com/theexperiencecompany/gaia/issues/3029)) ([1a47a72](https://github.com/theexperiencecompany/gaia/commit/1a47a7223e29082b513144dc3119b9ae1140fa58))
* **web:** optimize navigation, interactions, bundles, and local dev RAM/CPU ([#3105](https://github.com/theexperiencecompany/gaia/issues/3105)) ([29d7a68](https://github.com/theexperiencecompany/gaia/commit/29d7a68e08a1f94ee8e57c24464331c6dfa6a384))
* **web:** Safari downloads GAIA's player and animation once, not twice ([#2877](https://github.com/theexperiencecompany/gaia/issues/2877)) ([53d0522](https://github.com/theexperiencecompany/gaia/commit/53d0522da964dca9db18b2a67de10fffc2cbcdc4))
* **web:** serve prerendered pages from Cloudflare's edge cache ([#2521](https://github.com/theexperiencecompany/gaia/issues/2521)) ([3fd158c](https://github.com/theexperiencecompany/gaia/commit/3fd158c43a83dd7d2059b50d9ef5aff6c71be650))
* **web:** the chat page loads 39% less JavaScript ([#2522](https://github.com/theexperiencecompany/gaia/issues/2522)) ([e3f08fd](https://github.com/theexperiencecompany/gaia/commit/e3f08fd7812b7548049a991029afa85dbb2f11d1))
* **web:** the public site loads its page before its messages, session and login window ([#2861](https://github.com/theexperiencecompany/gaia/issues/2861)) ([20d4e58](https://github.com/theexperiencecompany/gaia/commit/20d4e5809bcbc5ec84d11b05dc27e2cf1b5b1b01))
* **web:** the Your GAIA picker opens full, and accessories go on at once ([#2901](https://github.com/theexperiencecompany/gaia/issues/2901)) ([57aa43e](https://github.com/theexperiencecompany/gaia/commit/57aa43e51f13e97ccb8da4c3facd9ac6d2562685))
* **web:** Your GAIA in Settings loads as somebody reaches for it ([81653bb](https://github.com/theexperiencecompany/gaia/commit/81653bb71c2ddc3dde41bd7db1bff01d9f74d613))
* **web:** Your GAIA in Settings opens with its tiles in place ([#2902](https://github.com/theexperiencecompany/gaia/issues/2902)) ([81653bb](https://github.com/theexperiencecompany/gaia/commit/81653bb71c2ddc3dde41bd7db1bff01d9f74d613))

## [0.29.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.28.0...web-v0.29.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* **browser:** drive the browser with browser-use 1.0 from the user's sandbox ([#2183](https://github.com/theexperiencecompany/gaia/issues/2183))

### Features

* **browser:** drive the browser with browser-use 1.0 from the user's sandbox ([#2183](https://github.com/theexperiencecompany/gaia/issues/2183)) ([0d689c4](https://github.com/theexperiencecompany/gaia/commit/0d689c4ca4c4b8224270570e44e0dcce41ad1a0e))
* **desktop:** load heygaia.io instead of a bundled web app; working restart-to-update ([#2184](https://github.com/theexperiencecompany/gaia/issues/2184)) ([8dc6b7c](https://github.com/theexperiencecompany/gaia/commit/8dc6b7ccc14934bba3d55b812cb7d41ac18f259c))

## [0.28.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.27.0...web-v0.28.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* CHROMADB_HOST, CHROMADB_PORT and GAIA_CHROMA_COLLECTION_SUFFIX are gone and the chromadb compose service is removed. A self-host install that has not run CLI 0.8.0 must update through CLI 0.8.0 first: that release copies conversation chunks out of ChromaDB, and this one refuses to start until it has. Keep the gaia-selfhost_chroma_data volume until then; after that it is orphaned and can be deleted.

### Features

* **browser:** the executor drives the browser itself; delete the Browser-Use job path ([#2088](https://github.com/theexperiencecompany/gaia/issues/2088)) ([08d7297](https://github.com/theexperiencecompany/gaia/commit/08d72977cf639a2f8678340bbd45de6ed2bf0a96))
* remove ChromaDB ([b5e92d3](https://github.com/theexperiencecompany/gaia/commit/b5e92d357734ef6522bd7750fc77089878d6f1e2))


### Bug Fixes

* **api:** refuse to boot without the browser takeover secret; approval card names the real reason ([#2136](https://github.com/theexperiencecompany/gaia/issues/2136)) ([403ba3b](https://github.com/theexperiencecompany/gaia/commit/403ba3b421e0707c7bbcd561227b5dd8f2e1c117))
* **seo:** link every community marketplace page from the one before it ([#2167](https://github.com/theexperiencecompany/gaia/issues/2167)) ([3874c4a](https://github.com/theexperiencecompany/gaia/commit/3874c4a38fedf6eb31df19fd992b963686ba597c))
* **seo:** link every community marketplace page from the one before it, so a category of one is not an orphan ([3874c4a](https://github.com/theexperiencecompany/gaia/commit/3874c4a38fedf6eb31df19fd992b963686ba597c))

## [0.27.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.26.0...web-v0.27.0) (2026-12-05)


### Features

* **api:** give tracked-todo trigger subscriptions a lifetime: max_fires and expires_at ([#2066](https://github.com/theexperiencecompany/gaia/issues/2066)) ([4511b6c](https://github.com/theexperiencecompany/gaia/commit/4511b6c7052e4e848f31c2f481057a744f62e6e4))
* **api:** resume a chat, todo or workflow once the user connects or configures what it asked for ([#1779](https://github.com/theexperiencecompany/gaia/issues/1779)) ([e99a935](https://github.com/theexperiencecompany/gaia/commit/e99a935b339fd666c409883d9093ac413b6fd8d2))
* **bots:** render interactive tool cards on the conversation runtime ([#2085](https://github.com/theexperiencecompany/gaia/issues/2085)) ([743a0f0](https://github.com/theexperiencecompany/gaia/commit/743a0f05868cf71a7f7d5fba5c6b61b52cb91e63))
* **briefing:** daily and weekly briefs, heygaia.link sharing, and OpenUI artifacts ([#1853](https://github.com/theexperiencecompany/gaia/issues/1853)) ([b0c7d7c](https://github.com/theexperiencecompany/gaia/commit/b0c7d7c38edec5d4d4e7a1b497b792efe5b925ec))
* **ci:** nx decides what CI runs; stop the self-made flakes and silent passes ([#1569](https://github.com/theexperiencecompany/gaia/issues/1569)) ([c722c9c](https://github.com/theexperiencecompany/gaia/commit/c722c9c021df2a050773dfe34cb2d9040bed2aeb))
* **conversation:** the conversation-runtime redesign (stack [#1716](https://github.com/theexperiencecompany/gaia/issues/1716)–[#1723](https://github.com/theexperiencecompany/gaia/issues/1723), landed as one) ([#1723](https://github.com/theexperiencecompany/gaia/issues/1723)) ([8ff2293](https://github.com/theexperiencecompany/gaia/commit/8ff2293d14eb97e6fba582ba1b1fdb9dc3a99730))
* **delivery:** presence-aware, one-place proactive messaging ([#1523](https://github.com/theexperiencecompany/gaia/issues/1523)) ([39887cf](https://github.com/theexperiencecompany/gaia/commit/39887cfe9e9fe0b6c7a1fe5daa916cf09eac2b2f))
* **inbox:** JEV buckets the desk's mail into reply, waiting, act, fyi and junk; gate skips stay bounded ([#1667](https://github.com/theexperiencecompany/gaia/issues/1667)) ([29f0697](https://github.com/theexperiencecompany/gaia/commit/29f0697a512c1d0fcd8037c49e2795f21073bbe3))
* **observability:** every alert rule reaches prod, every user-facing failure has a signal, and alerts name what broke ([#1911](https://github.com/theexperiencecompany/gaia/issues/1911)) ([e8ea875](https://github.com/theexperiencecompany/gaia/commit/e8ea8752ea7eda08d6a0d36681ebf7fb41553e32))
* **onboarding:** ask where the user heard about GAIA ([#1967](https://github.com/theexperiencecompany/gaia/issues/1967)) ([197f123](https://github.com/theexperiencecompany/gaia/commit/197f123ee928733f96d947979a43bd7066749f02))
* **onboarding:** first conversations users can trust, in their language ([#1584](https://github.com/theexperiencecompany/gaia/issues/1584)) ([9326f82](https://github.com/theexperiencecompany/gaia/commit/9326f82aaf40dfd220c99d8fb7d9a1ff6ea0b241))
* **settings:** open a linked Telegram, WhatsApp or iMessage chat from linked accounts ([#1633](https://github.com/theexperiencecompany/gaia/issues/1633)) ([b6eb365](https://github.com/theexperiencecompany/gaia/commit/b6eb36542021563f8dfbaa855b9763f0ce4f955e))
* **settings:** quiet hours are the user's own, set on a noon-to-noon slider ([#1664](https://github.com/theexperiencecompany/gaia/issues/1664)) ([074b108](https://github.com/theexperiencecompany/gaia/commit/074b1089d6e92d0b64988fbcdbf4b53f13db9939))
* **todos:** give every tracked todo its own chat, led by what woke each run ([#1561](https://github.com/theexperiencecompany/gaia/issues/1561)) ([7fa8464](https://github.com/theexperiencecompany/gaia/commit/7fa84648be37066f58b4929dc0f8a0c468d8f1f9))
* **web:** an unpaid account stays in the app behind the upgrade wall, which links to the plans ([#1941](https://github.com/theexperiencecompany/gaia/issues/1941)) ([0839de7](https://github.com/theexperiencecompany/gaia/commit/0839de742431f7fc203fb93fb914e3dd245d71fe))
* **web:** Briefings settings shows and sets the one chat app briefs go to ([#1956](https://github.com/theexperiencecompany/gaia/issues/1956)) ([f2a8fad](https://github.com/theexperiencecompany/gaia/commit/f2a8fad1aa483ff61bb6f910ae1f2d5a5a337f3f))
* **web:** chat day dividers and a notifications panel layout pass ([#1953](https://github.com/theexperiencecompany/gaia/issues/1953)) ([7862f06](https://github.com/theexperiencecompany/gaia/commit/7862f06c8f58322b7c372bf03f25a1d4ad8b8ac7))
* **web:** migrate HeroUI v2 → v3 (perf 77→100) ([#1577](https://github.com/theexperiencecompany/gaia/issues/1577)) ([61acd9c](https://github.com/theexperiencecompany/gaia/commit/61acd9c8b6cfacbebb5d161714756addd1dbe991))
* **web:** nonce-based Content-Security-Policy at the edge, report-only first ([#1764](https://github.com/theexperiencecompany/gaia/issues/1764)) ([297ab43](https://github.com/theexperiencecompany/gaia/commit/297ab43a046ff47dc5fbc2930a4c97d46933d469))
* **web:** see, edit and turn off a job's Runs only when rule ([#1661](https://github.com/theexperiencecompany/gaia/issues/1661)) ([e89213c](https://github.com/theexperiencecompany/gaia/commit/e89213c039dfe86ae238d1d0bdf0cbc8b896243a))
* **web:** the visible fixes from the heygaia.io audit ([#1539](https://github.com/theexperiencecompany/gaia/issues/1539)) ([fc67d3d](https://github.com/theexperiencecompany/gaia/commit/fc67d3d8301634b4cd807ab6e3a5ee8c18861bc1))
* **workflows:** GAIA writes a job's Runs only when condition as it creates it ([#1660](https://github.com/theexperiencecompany/gaia/issues/1660)) ([6beec4d](https://github.com/theexperiencecompany/gaia/commit/6beec4d9752b9c504d20bd6eb68907f8cc180343))


### Bug Fixes

* **api:** a tool card keeps at most the output the model is given, and says when it was cut ([#1954](https://github.com/theexperiencecompany/gaia/issues/1954)) ([5d4073a](https://github.com/theexperiencecompany/gaia/commit/5d4073ad2d5f2189fbe5b1aec400d4b38d0f146d))
* **bots:** point every bot link at one set of handles ([#1672](https://github.com/theexperiencecompany/gaia/issues/1672)) ([68858b3](https://github.com/theexperiencecompany/gaia/commit/68858b3cc47eacf4552a860e09050958500231e1))
* **briefing:** briefs cover every app, never report stale items as new, and share scout setup across users ([#2031](https://github.com/theexperiencecompany/gaia/issues/2031)) ([057d690](https://github.com/theexperiencecompany/gaia/commit/057d690fc2e4c6e359d180839e485b7af2259b02))
* **browser:** serve the live view under /api/v1 so its socket upgrades behind every proxy ([#1578](https://github.com/theexperiencecompany/gaia/issues/1578)) ([35625ca](https://github.com/theexperiencecompany/gaia/commit/35625ca019f70c057165ac0a95d2c26780bacba8))
* **chat:** bot DM chats stay cached and sync incrementally instead of reloading in full ([#1691](https://github.com/theexperiencecompany/gaia/issues/1691)) ([3f85a3f](https://github.com/theexperiencecompany/gaia/commit/3f85a3f40c898a8319641af3f6225dca87eee365))
* **checkout:** keep the Dodo overlay in the app and never strand a payer ([#1587](https://github.com/theexperiencecompany/gaia/issues/1587)) ([ae8550b](https://github.com/theexperiencecompany/gaia/commit/ae8550bc4f5da7ae743ae24e6baac4ab06e89bbc))
* **ci:** a dispatched run off master builds the web bundle as a check ([#1844](https://github.com/theexperiencecompany/gaia/issues/1844)) ([62756e3](https://github.com/theexperiencecompany/gaia/commit/62756e38329b1ea54701b62b31ceecc0517331a1))
* **ci:** commit hooks install node_modules once in a fresh worktree ([#1818](https://github.com/theexperiencecompany/gaia/issues/1818)) ([fba3a25](https://github.com/theexperiencecompany/gaia/commit/fba3a2569a9806a2bfb5d82aa4f9fa46d9dd923f))
* **ci:** every web build presents INTERNAL_API_TOKEN, and a tokenless build waits out a 429 ([#1895](https://github.com/theexperiencecompany/gaia/issues/1895)) ([a5b5e86](https://github.com/theexperiencecompany/gaia/commit/a5b5e86f8470996e3e2435bef2f00907fbfe157f))
* **ci:** stop six tooling traps agents hit landing a stacked PR ([#1730](https://github.com/theexperiencecompany/gaia/issues/1730)) ([7371fe8](https://github.com/theexperiencecompany/gaia/commit/7371fe8250245ff8d5fe1c5ae665575eb4910aa8))
* **comms:** one GAIA that reacts instead of replying "on it" and never claims unconfirmed work ([#1669](https://github.com/theexperiencecompany/gaia/issues/1669)) ([254537b](https://github.com/theexperiencecompany/gaia/commit/254537b4982dc1d6b2752516a5a3ba8bfd161407))
* **deps:** close the open npm Dependabot alerts ([#1630](https://github.com/theexperiencecompany/gaia/issues/1630)) ([7b2c8cd](https://github.com/theexperiencecompany/gaia/commit/7b2c8cdfb6e9b7553ea0d025a139368a46a30b53))
* **dev:** a worktree's web dev server reads its own apps/web/.env ([#1821](https://github.com/theexperiencecompany/gaia/issues/1821)) ([fd6f261](https://github.com/theexperiencecompany/gaia/commit/fd6f2616f6278a03e17cf746fb14e7f7022e85ed))
* **dev:** the web dev server targets this worktree's API port ([#1598](https://github.com/theexperiencecompany/gaia/issues/1598)) ([c40d623](https://github.com/theexperiencecompany/gaia/commit/c40d6231b5bc843c01540619f54ec186bce7f5b7))
* **e2e:** the screen tests serve remote optimized images locally ([#1949](https://github.com/theexperiencecompany/gaia/issues/1949)) ([16298c7](https://github.com/theexperiencecompany/gaia/commit/16298c78db012ade504755b03a9900f995ed227c))
* **executor:** a finished background result is never thrown away; Stop stops the run ([#1586](https://github.com/theexperiencecompany/gaia/issues/1586)) ([0a3a7e2](https://github.com/theexperiencecompany/gaia/commit/0a3a7e2873ddcd7c976b1c4535679667bc3a6e68))
* inbox desk drafts first, background handoffs reach the user, "stop asking" grants permission, WorkOS impersonation ([#2092](https://github.com/theexperiencecompany/gaia/issues/2092)) ([ad3cb79](https://github.com/theexperiencecompany/gaia/commit/ad3cb799cde749e4cc8d18578c626bba97698219))
* **integrations:** connect links show what they connect, Dodo re-registers a forgotten client, and the clients use generated API types ([#1972](https://github.com/theexperiencecompany/gaia/issues/1972)) ([4c4f833](https://github.com/theexperiencecompany/gaia/commit/4c4f8331b6763ffecdb43037115dba0f494ea9bb))
* **integrations:** one connect card per run, then calls to that integration are refused ([#1583](https://github.com/theexperiencecompany/gaia/issues/1583)) ([60eb7c7](https://github.com/theexperiencecompany/gaia/commit/60eb7c7684cb5c3f6822885b5cb7a607c1b9a997))
* **integrations:** plain error copy when a connect fails ([#1662](https://github.com/theexperiencecompany/gaia/issues/1662)) ([7213bd1](https://github.com/theexperiencecompany/gaia/commit/7213bd19dc9ae18b79b9e2a17361ede264b6d227))
* **llm:** a stalled model stream falls back after 45 s instead of hanging to the invoke ceiling ([#1982](https://github.com/theexperiencecompany/gaia/issues/1982)) ([3a3392c](https://github.com/theexperiencecompany/gaia/commit/3a3392c2f52f79efcc9d3a0027498840951e1b3b))
* **onboarding:** one server event per wizard step, retrying answers save, wait for the bot link, log out ([#1591](https://github.com/theexperiencecompany/gaia/issues/1591)) ([735f860](https://github.com/theexperiencecompany/gaia/commit/735f8606c2cdfcabf67d2ee4470bc7f131d6c23a))
* **seo:** Core SEO and Links: meta descriptions in window, indexable /signup, /manifesto folded into /about ([#1763](https://github.com/theexperiencecompany/gaia/issues/1763)) ([4fa4407](https://github.com/theexperiencecompany/gaia/commit/4fa440723ad379b8cd5ff74db39227356f39bcf4))
* **seo:** every page description fits the snippet window, and the audit fails on warnings ([#1531](https://github.com/theexperiencecompany/gaia/issues/1531)) ([167d58c](https://github.com/theexperiencecompany/gaia/commit/167d58ca73ae927155e0c4abd5bc5159c3a45963))
* **seo:** full-crawl Links and URL Structure to 100, family pages ship half the CSS ([#1797](https://github.com/theexperiencecompany/gaia/issues/1797)) ([dad3377](https://github.com/theexperiencecompany/gaia/commit/dad3377db52ed03387c354463b07094c22c7f935))
* **seo:** give hub children, categories and paginated hubs a contextual inbound link ([#1740](https://github.com/theexperiencecompany/gaia/issues/1740)) ([f590a9e](https://github.com/theexperiencecompany/gaia/commit/f590a9e27629e5af50c197bcbe7e7a2efe9ab3da))
* **seo:** live-crawl findings after [#1797](https://github.com/theexperiencecompany/gaia/issues/1797), and no session-only calls for signed-out visitors ([#1822](https://github.com/theexperiencecompany/gaia/issues/1822)) ([494728e](https://github.com/theexperiencecompany/gaia/commit/494728e7373af05feac2c26e19003203b4ed4bdb))
* **seo:** paginated hubs self-canonicalise with their own titles, /features caching, app-route and dev-host leaks ([#1719](https://github.com/theexperiencecompany/gaia/issues/1719)) ([5a32a3b](https://github.com/theexperiencecompany/gaia/commit/5a32a3b22a4cf338921a67ef5f75c6021d8b0fc4))
* **seo:** real fixes for the squirrelscan Links, URL, Content, Images and title findings ([#1702](https://github.com/theexperiencecompany/gaia/issues/1702)) ([1d90922](https://github.com/theexperiencecompany/gaia/commit/1d90922d2f6bccb282875a82569f17b20b034ec4))
* **seo:** retry dropped connections in the post-deploy audit, regenerate the live squirrel baseline ([#1828](https://github.com/theexperiencecompany/gaia/issues/1828)) ([0d638b6](https://github.com/theexperiencecompany/gaia/commit/0d638b677721137a398b770741c65052b5a44488))
* **seo:** what an independent squirrelscan audit of heygaia.io found ([#1535](https://github.com/theexperiencecompany/gaia/issues/1535)) ([3724461](https://github.com/theexperiencecompany/gaia/commit/3724461e118da4b8a91b18a3260ff914c4c18763))
* **tooling:** commit hooks take seconds, not minutes ([#2126](https://github.com/theexperiencecompany/gaia/issues/2126)) ([b0859a6](https://github.com/theexperiencecompany/gaia/commit/b0859a6fa4a4b3348e78f8f13c3da6cd1bbe0f25))
* usage stops at 100% of the monthly allowance with a clear reset date; visible attachment limits ([#1582](https://github.com/theexperiencecompany/gaia/issues/1582)) ([fcfa685](https://github.com/theexperiencecompany/gaia/commit/fcfa6850cafff3a21fa27d7148b57bcde0f85618))
* **usage:** budget-wall cards name the wall that bound, and bots relay its message ([#1663](https://github.com/theexperiencecompany/gaia/issues/1663)) ([f97cea1](https://github.com/theexperiencecompany/gaia/commit/f97cea101c56c03adb9ec265dffbc6938f9007f3))
* **voice:** route each room to its own environment's agent and speak backend errors ([#1769](https://github.com/theexperiencecompany/gaia/issues/1769)) ([343526b](https://github.com/theexperiencecompany/gaia/commit/343526b99a9342273a40d9203d0ff0371bf1f64e))
* **web:** /contact form looped on re-render (React [#301](https://github.com/theexperiencecompany/gaia/issues/301)) ([#1537](https://github.com/theexperiencecompany/gaia/issues/1537)) ([5ffe91b](https://github.com/theexperiencecompany/gaia/commit/5ffe91b9811a91498ca06c3cc6711bcd832cbd90))
* **web:** /settings answers a real 307 instead of a meta-refresh reload ([#1796](https://github.com/theexperiencecompany/gaia/issues/1796)) ([408ec81](https://github.com/theexperiencecompany/gaia/commit/408ec8132136ad234262ac119a2c6124d142a343))
* **web:** /thanks loads tool favicons from the favicon service, never from the tool's own site ([#1921](https://github.com/theexperiencecompany/gaia/issues/1921)) ([95f558b](https://github.com/theexperiencecompany/gaia/commit/95f558b58b453c527d11980fa02dfa60bd6c6f67))
* **web:** a todo's coloured chips take their text colour from their chip colour ([#1666](https://github.com/theexperiencecompany/gaia/issues/1666)) ([bcddbf5](https://github.com/theexperiencecompany/gaia/commit/bcddbf59c31b5005160376e677f0123468ff6c10))
* **web:** clear squirrel's crawl, image, social and schema leftovers at their source ([#1739](https://github.com/theexperiencecompany/gaia/issues/1739)) ([f345259](https://github.com/theexperiencecompany/gaia/commit/f3452595f452fee13bcf5145c373f093f12691af))
* **web:** clear the easy squirrel a11y and content findings ([#1640](https://github.com/theexperiencecompany/gaia/issues/1640)) ([376f65c](https://github.com/theexperiencecompany/gaia/commit/376f65c04e69d0fe61436aba2d2195fd4ce708b3))
* **web:** direct CDN URLs for author avatars (Ahrefs broken images) ([#1575](https://github.com/theexperiencecompany/gaia/issues/1575)) ([f626977](https://github.com/theexperiencecompany/gaia/commit/f626977743220d193b7d6912cbaa4e7c69c66a5e))
* **web:** e2e screen fixtures read the database the API under test uses ([#2140](https://github.com/theexperiencecompany/gaia/issues/2140)) ([24c9d6d](https://github.com/theexperiencecompany/gaia/commit/24c9d6d7bbcf6d8b1db97e4b4000a8df58683c3d))
* **web:** flat ButtonGroups keep their v2 soft fills ([#2001](https://github.com/theexperiencecompany/gaia/issues/2001)) ([b885e31](https://github.com/theexperiencecompany/gaia/commit/b885e316381dc38f55d368bbbae642d7e78cd545))
* **web:** HttpOnly locale cookie (Security 96) ([#1559](https://github.com/theexperiencecompany/gaia/issues/1559)) ([b23ac96](https://github.com/theexperiencecompany/gaia/commit/b23ac96efc66ba07e6b37208c8bdafd6b48d72ce))
* **web:** landing hubs open with a short line instead of a paragraph wall ([#1701](https://github.com/theexperiencecompany/gaia/issues/1701)) ([40c2c4b](https://github.com/theexperiencecompany/gaia/commit/40c2c4bf1d43b10f52a6fc8b484f0f530ddebaaa))
* **web:** lowercase the pt-BR locale segment (URL Structure 100) ([#1574](https://github.com/theexperiencecompany/gaia/issues/1574)) ([e19c069](https://github.com/theexperiencecompany/gaia/commit/e19c069851636d84bca68ccf0a1448ae3749e6e7))
* **web:** notifications get a header check button, the app's pill tabs, and titles that truncate ([#1959](https://github.com/theexperiencecompany/gaia/issues/1959)) ([68728e5](https://github.com/theexperiencecompany/gaia/commit/68728e5df3c1e8a1206743e490cd84e9991d3947))
* **web:** one owner removes the deployed source maps; the landing check runs on every build ([#1614](https://github.com/theexperiencecompany/gaia/issues/1614)) ([118c5b8](https://github.com/theexperiencecompany/gaia/commit/118c5b8b367e35f700ca1f1a68accd125376e99b))
* **web:** pricing page fails the render when the plan fetch fails ([#1908](https://github.com/theexperiencecompany/gaia/issues/1908)) ([987a99e](https://github.com/theexperiencecompany/gaia/commit/987a99e18395afcf008744687aba568532b41b4a))
* **web:** rebuild public pages the moment a published integration or workflow changes ([#1937](https://github.com/theexperiencecompany/gaia/issues/1937)) ([0d88b89](https://github.com/theexperiencecompany/gaia/commit/0d88b89feec14b2c66a9321da614ce353e004dc4))
* **web:** recover stale-deploy module errors behind the route error boundary ([#1485](https://github.com/theexperiencecompany/gaia/issues/1485)) ([2b2eb98](https://github.com/theexperiencecompany/gaia/commit/2b2eb984e644ce220e7232faf07f0808cbdca397))
* **web:** repair the chat composer, workflow card widths, and settings flyouts ([#1857](https://github.com/theexperiencecompany/gaia/issues/1857)) ([571ff7b](https://github.com/theexperiencecompany/gaia/commit/571ff7bb5a40bd8716b82b6f6835e27e18fb173d))
* **web:** restore /feed and stop serving source maps ([#1563](https://github.com/theexperiencecompany/gaia/issues/1563)) ([7243781](https://github.com/theexperiencecompany/gaia/commit/72437810b971d29c76730a9741f1286fda8351a2))
* **web:** restore v2 chip styling after the HeroUI v3 upgrade ([#1989](https://github.com/theexperiencecompany/gaia/issues/1989)) ([2209c49](https://github.com/theexperiencecompany/gaia/commit/2209c49f584d6eb63aa2e1048de1dc2bae0de030))
* **web:** retry server API reads during the build instead of failing on a slow response ([#1648](https://github.com/theexperiencecompany/gaia/issues/1648)) ([1539b0e](https://github.com/theexperiencecompany/gaia/commit/1539b0e4e26129771ecb80cf21c4b413d2e57735))
* **web:** scan tracked files with one git grep in the public-images test ([#1643](https://github.com/theexperiencecompany/gaia/issues/1643)) ([43e0e5e](https://github.com/theexperiencecompany/gaia/commit/43e0e5e235d939d59e6c81304a982361a9072fc0))
* **web:** the 404 page is styled again, and a rendered class with no CSS fails the worker smoke ([#1936](https://github.com/theexperiencecompany/gaia/issues/1936)) ([0c06ef6](https://github.com/theexperiencecompany/gaia/commit/0c06ef66568f37241b0ef55393d050bb249c276a))
* **web:** the build fetches marketplace data once and retries, instead of once per page ([#1760](https://github.com/theexperiencecompany/gaia/issues/1760)) ([5ebb45b](https://github.com/theexperiencecompany/gaia/commit/5ebb45b0e189ceb21bbad6dd1a40e6dbde428c2e))
* **web:** the build retries a 502/503/504 from the API gateway instead of failing on the first one ([#1910](https://github.com/theexperiencecompany/gaia/issues/1910)) ([ee09275](https://github.com/theexperiencecompany/gaia/commit/ee092756b7429e8420746f3e067995b38e8cdfb3))
* **web:** todo sidebar, rule popover, integrations double sidebar and long chat links ([#2046](https://github.com/theexperiencecompany/gaia/issues/2046)) ([2c2ced1](https://github.com/theexperiencecompany/gaia/commit/2c2ced158123fb52ffe57d7b7979d4e8542e80dd))
* **web:** unpaid accounts never touch the paid app shell ([#1585](https://github.com/theexperiencecompany/gaia/issues/1585)) ([34c1b73](https://github.com/theexperiencecompany/gaia/commit/34c1b73e6371f519d164a719f9d5892c628d5c87))


### Performance Improvements

* **ci:** deploy the commit the merge queue tested, and start 12 jobs per PR push instead of 18 ([#1863](https://github.com/theexperiencecompany/gaia/issues/1863)) ([04d040b](https://github.com/theexperiencecompany/gaia/commit/04d040b869f8365d78f66af2fb811ad345151342))
* **ci:** web e2e and bot scenarios run in two shards each instead of one 33-minute job ([#1877](https://github.com/theexperiencecompany/gaia/issues/1877)) ([6c5ef98](https://github.com/theexperiencecompany/gaia/commit/6c5ef988fbf187ab671c53f16d1eac1bb248dcc6))
* **conversation:** the events stream sends each card once, changes as patches, and resumes after a head ([#1945](https://github.com/theexperiencecompany/gaia/issues/1945)) ([d85016a](https://github.com/theexperiencecompany/gaia/commit/d85016a7deaa23ad70eaca7276a02398d03d0dff))
* **web:** a third less JavaScript on phones (marketing 46→59 on home), no visible change ([#1766](https://github.com/theexperiencecompany/gaia/issues/1766)) ([890996d](https://github.com/theexperiencecompany/gaia/commit/890996df5c601edea66ee3094882d08addbd2262))
* **web:** drop the 1920w phone_dock variant (last oversized image) ([#1576](https://github.com/theexperiencecompany/gaia/issues/1576)) ([f888784](https://github.com/theexperiencecompany/gaia/commit/f888784d02e43ecae8d5e2fb14bfb2eed3c98e00))
* **web:** fixed-width phone_dock so the 1920w variant cannot exist ([f888784](https://github.com/theexperiencecompany/gaia/commit/f888784d02e43ecae8d5e2fb14bfb2eed3c98e00))
* **web:** marketing pages stop loading the chat stack, PostHog SDK and OpenUI CSS ([#1540](https://github.com/theexperiencecompany/gaia/issues/1540)) ([63d885e](https://github.com/theexperiencecompany/gaia/commit/63d885e35fd2e27773213c4a2337097f75a91063))
* **web:** max-age + Last-Modified for the ISR hub pages ([#1571](https://github.com/theexperiencecompany/gaia/issues/1571)) ([91b3ad9](https://github.com/theexperiencecompany/gaia/commit/91b3ad9eb92f2aefdf029f5baf8d5458710b29d3))
* **web:** phone_dock at display width, fewer duplicate image loads ([#1570](https://github.com/theexperiencecompany/gaia/issues/1570)) ([bfc8c70](https://github.com/theexperiencecompany/gaia/commit/bfc8c70bd00c25f944948eeb5f75488596603a5c))
* **web:** request phone_dock at its display width, stop double-loading it ([bfc8c70](https://github.com/theexperiencecompany/gaia/commit/bfc8c70bd00c25f944948eeb5f75488596603a5c))
* **web:** strip source-map comments, extend hub caching, cap phone_dock ([#1573](https://github.com/theexperiencecompany/gaia/issues/1573)) ([07fe512](https://github.com/theexperiencecompany/gaia/commit/07fe51202069c0d77d295340cbf8162ca65a2380))
* **web:** the signed-in app mounts without waiting for the plan read ([#1935](https://github.com/theexperiencecompany/gaia/issues/1935)) ([71d5726](https://github.com/theexperiencecompany/gaia/commit/71d5726176c6f44de7195abd22ed3129e9ea08ca))

## [0.26.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.25.0...web-v0.26.0) (2026-10-26)


### Features

* activation-mode executor, HIL approval ledger, native reactions ([#1252](https://github.com/theexperiencecompany/gaia/issues/1252)) ([e183f36](https://github.com/theexperiencecompany/gaia/commit/e183f365bf341d5b17df06e4d164ef4756da6cba))
* **agent:** per-user standing instructions with approval-gated agent saves, and a skill update path ([#1478](https://github.com/theexperiencecompany/gaia/issues/1478)) ([819d2e0](https://github.com/theexperiencecompany/gaia/commit/819d2e064556d34df4bc751213449ae0559ac006))
* **analytics:** attribute every server event, make dedupe real, add user:active ([#1337](https://github.com/theexperiencecompany/gaia/issues/1337)) ([701ef79](https://github.com/theexperiencecompany/gaia/commit/701ef7992a961db4201ec68733f5c0ebad5124a4))
* **analytics:** one typed event catalog behind every PostHog capture ([#1334](https://github.com/theexperiencecompany/gaia/issues/1334)) ([22015dc](https://github.com/theexperiencecompany/gaia/commit/22015dc67ad68ed43fc6be5803a46d9e9888e002))
* **api:** benchmark end-to-end chat turn latency ([#1229](https://github.com/theexperiencecompany/gaia/issues/1229)) ([dd8637b](https://github.com/theexperiencecompany/gaia/commit/dd8637b6ace24760873cd11177cd95b922bb8a13))
* **api:** one error envelope, response models everywhere, generated TS types with a drift gate ([#1218](https://github.com/theexperiencecompany/gaia/issues/1218)) ([9a5aef8](https://github.com/theexperiencecompany/gaia/commit/9a5aef8b1dd98665b88638ca9dcaeb2332a0a14a))
* bring back the non-browser work cut from [#876](https://github.com/theexperiencecompany/gaia/issues/876) ([#1296](https://github.com/theexperiencecompany/gaia/issues/1296)) ([3c63e24](https://github.com/theexperiencecompany/gaia/commit/3c63e24e33fa93d102a3fc24b3f3c9d01a5dba71))
* **browser:** agentic web browsing with Jev and Browser-Use, Chrome by default and Obscura opt-in ([#876](https://github.com/theexperiencecompany/gaia/issues/876)) ([97d85d3](https://github.com/theexperiencecompany/gaia/commit/97d85d326c2732a629a65852781512d9baa0c106))
* **comms:** write the silence and reaction directives as tags ([#1274](https://github.com/theexperiencecompany/gaia/issues/1274)) ([c45349b](https://github.com/theexperiencecompany/gaia/commit/c45349baf5e0b700d9f1bbdc3457349bc5474815))
* **email:** inbox desk, thread todos, standing rules and sub-todos (combined stack) ([#1341](https://github.com/theexperiencecompany/gaia/issues/1341)) ([16c9682](https://github.com/theexperiencecompany/gaia/commit/16c9682af1909f510e2cb36f76e96452b66d5776))
* **integrations:** connect several accounts per Composio integration ([#1315](https://github.com/theexperiencecompany/gaia/issues/1315)) ([3726cec](https://github.com/theexperiencecompany/gaia/commit/3726cec408bd91ae9a523a2b52311fb415b5da8f))
* **onboarding:** first-steps activation checklist, derived from real signals ([#1202](https://github.com/theexperiencecompany/gaia/issues/1202)) ([ac5741a](https://github.com/theexperiencecompany/gaia/commit/ac5741a2f7ec90e1cb3a27fe31de206a5821d01c))
* paid-only GAIA — subscription gate, pay-first onboarding, one-tap bot linking ([#1161](https://github.com/theexperiencecompany/gaia/issues/1161)) ([6f1a7a7](https://github.com/theexperiencecompany/gaia/commit/6f1a7a71429a7287a0422b9dcee2d84ef0456376))
* **pricing:** quote GAIA's price and discount code from the catalogue and server settings ([#1342](https://github.com/theexperiencecompany/gaia/issues/1342)) ([26424cb](https://github.com/theexperiencecompany/gaia/commit/26424cbe6f64ee46542e454278a118c5620fde61))
* **selfhost:** one-command self-hosting with a single AI key ([#1361](https://github.com/theexperiencecompany/gaia/issues/1361)) ([ef01b95](https://github.com/theexperiencecompany/gaia/commit/ef01b95063edeb9f4534557cfe8d893e704c7a79))
* **seo:** carry the content rewrite into the six translated locales ([#1425](https://github.com/theexperiencecompany/gaia/issues/1425)) ([a78441a](https://github.com/theexperiencecompany/gaia/commit/a78441aca2177851196fc56f6061395056fb721c))
* **seo:** compare and alternative pages for Saner.AI, Carly, Lifestack and Morgen ([#1451](https://github.com/theexperiencecompany/gaia/issues/1451)) ([f28bea1](https://github.com/theexperiencecompany/gaia/commit/f28bea1a9c53496cf5562cffb59d5249f7d48588))
* **seo:** marketplace and use-case titles lead with real searches; glossary links its automations ([#1433](https://github.com/theexperiencecompany/gaia/issues/1433)) ([73a96c7](https://github.com/theexperiencecompany/gaia/commit/73a96c792562646927d4b155c762a6af52b391bb))
* **seo:** one source for canonical links, locale-true internal links, crawlable marketplace ([#1426](https://github.com/theexperiencecompany/gaia/issues/1426)) ([d6713cf](https://github.com/theexperiencecompany/gaia/commit/d6713cf6f674510ee7f4c643c2f393ec5a76c6fb))
* **seo:** pages answer the queries ChatGPT and Gemini actually search ([#1524](https://github.com/theexperiencecompany/gaia/issues/1524)) ([fa12d1e](https://github.com/theexperiencecompany/gaia/commit/fa12d1eea7ac1831120d81ac0b621f83f71496c6))
* **seo:** pages for the AI assistant searches people make ([#1435](https://github.com/theexperiencecompany/gaia/issues/1435)) ([7bd6707](https://github.com/theexperiencecompany/gaia/commit/7bd67071e753c391a1f3b1da27e3cef86df45279))
* **seo:** rewrite programmatic page content from Search Console data ([#1424](https://github.com/theexperiencecompany/gaia/issues/1424)) ([df5093c](https://github.com/theexperiencecompany/gaia/commit/df5093c91a5b61292387395e4fe903a275d604cd))
* **seo:** submit the pages each production deploy changed to IndexNow ([#1432](https://github.com/theexperiencecompany/gaia/issues/1432)) ([b908891](https://github.com/theexperiencecompany/gaia/commit/b908891d588ced1be527a792b060e688dea51372))
* **seo:** the pages just off page 1 answer what people actually search ([#1434](https://github.com/theexperiencecompany/gaia/issues/1434)) ([cfbcfaa](https://github.com/theexperiencecompany/gaia/commit/cfbcfaa5b5302f4ca954338ae2f13dc158b43d3f))
* **seo:** titles and descriptions built on what people search, in every locale ([#1431](https://github.com/theexperiencecompany/gaia/issues/1431)) ([48df171](https://github.com/theexperiencecompany/gaia/commit/48df171d3296576ea5586586154d17d264074b98))
* **todos:** deliver a tracked todo's run result to the user's chat app ([#1250](https://github.com/theexperiencecompany/gaia/issues/1250)) ([ce61978](https://github.com/theexperiencecompany/gaia/commit/ce6197811130d43bab9d6cc9991f32c212adfd3c))
* **todos:** tracked todos always run on the agent; HIL ledger and code mode on by default ([#1269](https://github.com/theexperiencecompany/gaia/issues/1269)) ([08688d9](https://github.com/theexperiencecompany/gaia/commit/08688d9491f44aee0e4ef934955d54dd88cf8359))
* **ts:** make tsrs the repo's TypeScript compiler ([#1454](https://github.com/theexperiencecompany/gaia/issues/1454)) ([649279b](https://github.com/theexperiencecompany/gaia/commit/649279b386762a5c46a0a0e1cac863ee376e07ad))
* **web:** load the Fastlane script ([#1357](https://github.com/theexperiencecompany/gaia/issues/1357)) ([7b74c36](https://github.com/theexperiencecompany/gaia/commit/7b74c36f57c65648bc9fb36edea11012ccae258a))
* **web:** reactions on your messages look like iMessage tapbacks ([#1355](https://github.com/theexperiencecompany/gaia/issues/1355)) ([2ba8d5f](https://github.com/theexperiencecompany/gaia/commit/2ba8d5f2d26d7e520eee903897be36141e47a323))
* **web:** receipt-printer celebration for post-payment success ([#1079](https://github.com/theexperiencecompany/gaia/issues/1079)) ([3ccb4df](https://github.com/theexperiencecompany/gaia/commit/3ccb4df36cb9f4abe253e7205ecb05636208f183))
* **web:** serve the GAIA CLI installer at heygaia.io/install.sh ([#1419](https://github.com/theexperiencecompany/gaia/issues/1419)) ([d630880](https://github.com/theexperiencecompany/gaia/commit/d630880fd6de19772d7023a3c42c8f4653a8d66a))


### Bug Fixes

* **analytics:** count real failures and opens, and carry turn, decision and paid-state properties ([#1339](https://github.com/theexperiencecompany/gaia/issues/1339)) ([d512320](https://github.com/theexperiencecompany/gaia/commit/d51232044c37e200f07b599451ae786f3310559c))
* **analytics:** one PostHog identity per person and no silent analytics outages ([#1319](https://github.com/theexperiencecompany/gaia/issues/1319)) ([152f790](https://github.com/theexperiencecompany/gaia/commit/152f7902a0f0d54ed457497ca3a00661589e146e))
* bot connect links survive link previews; comms resumes unblocked work and acks with reactions ([#1307](https://github.com/theexperiencecompany/gaia/issues/1307)) ([69ed85d](https://github.com/theexperiencecompany/gaia/commit/69ed85dd753da48e96bee55b75e26ee1ae10f4ff))
* **chat:** a card that fails to render no longer blanks the conversation ([#1365](https://github.com/theexperiencecompany/gaia/issues/1365)) ([1c8980a](https://github.com/theexperiencecompany/gaia/commit/1c8980a14bf03cc5ece9b0c2f40780f72d34a1b4))
* **chat:** a retried model call shows its reply once, and a failed turn sends one error frame ([#1373](https://github.com/theexperiencecompany/gaia/issues/1373)) ([4f3fe92](https://github.com/theexperiencecompany/gaia/commit/4f3fe92ee79b06e2f25f09b93b925c3a6942798c))
* **chat:** a single dollar sign is currency, not math ([#1277](https://github.com/theexperiencecompany/gaia/issues/1277)) ([6d8270d](https://github.com/theexperiencecompany/gaia/commit/6d8270d46b5ef4272851d69649cae870b7e08375))
* **chat:** keep a reaction turn's tool cards on screen ([#1397](https://github.com/theexperiencecompany/gaia/issues/1397)) ([720d108](https://github.com/theexperiencecompany/gaia/commit/720d108662a96663ec6617d38400dc2d26b8c040))
* **ci:** fail the build step when the web build fails, and clear the test_ci_remote complexity violation ([#1499](https://github.com/theexperiencecompany/gaia/issues/1499)) ([59f2960](https://github.com/theexperiencecompany/gaia/commit/59f2960e282ff8c6b9bd4ecc6f872773fdd4d5eb))
* **ci:** fail the build step when the web build fails, and lint Python outside nx projects ([59f2960](https://github.com/theexperiencecompany/gaia/commit/59f2960e282ff8c6b9bd4ecc6f872773fdd4d5eb))
* clear SonarCloud quality-gate bugs, vulnerabilities and hotspots ([#1266](https://github.com/theexperiencecompany/gaia/issues/1266)) ([318ec5e](https://github.com/theexperiencecompany/gaia/commit/318ec5ea6c1334a2bb333a459707be4a8080136e))
* drop the removed insights memory doc, per-runner trivy DB, sub-todos test timeout, run-delivery loop budget ([#1358](https://github.com/theexperiencecompany/gaia/issues/1358)) ([6ada85e](https://github.com/theexperiencecompany/gaia/commit/6ada85ef975beb383f54edfebc0ef60b805e7330))
* **files:** attach uploads to the conversation so agents read the real file ([#1469](https://github.com/theexperiencecompany/gaia/issues/1469)) ([b9d46d0](https://github.com/theexperiencecompany/gaia/commit/b9d46d03c571d3f92474b11d41526dce5d30b9b7))
* **integrations:** batch MCP credential checks, read-only status overlay ([#1306](https://github.com/theexperiencecompany/gaia/issues/1306)) ([4e254e4](https://github.com/theexperiencecompany/gaia/commit/4e254e423924a1088b34f6c2c731118818601d7c))
* **onboarding:** submit only on a user click, never from an effect ([#1325](https://github.com/theexperiencecompany/gaia/issues/1325)) ([dbdb8b4](https://github.com/theexperiencecompany/gaia/commit/dbdb8b400fac690e724ed29e0569bbbe56590116))
* **schedules:** one recurring-schedule rule, and blocked jobs pause instead of re-arming ([#1318](https://github.com/theexperiencecompany/gaia/issues/1318)) ([d74df65](https://github.com/theexperiencecompany/gaia/commit/d74df65db670e2ece174054c0c669034e314f2e9))
* **security:** move node to 24.22.1 and make toolchain pins non-duplicable ([#1445](https://github.com/theexperiencecompany/gaia/issues/1445)) ([52c7f18](https://github.com/theexperiencecompany/gaia/commit/52c7f18a10ba5369e208d3c3b20f112a75c1875a))
* **seo:** nav and footer linked vanity redirects, ja Airtable description too short ([#1449](https://github.com/theexperiencecompany/gaia/issues/1449)) ([ebbecd9](https://github.com/theexperiencecompany/gaia/commit/ebbecd96e28866dd0bd22aaca43c2b8497eea4dc))
* **seo:** the site states GAIA's real pricing and licence in every locale ([#1436](https://github.com/theexperiencecompany/gaia/issues/1436)) ([f1ed54c](https://github.com/theexperiencecompany/gaia/commit/f1ed54cf7545c038e309bb3a5f38325958060812))
* **seo:** what a crawl of production found, plus a post-deploy audit so it stays fixed ([#1428](https://github.com/theexperiencecompany/gaia/issues/1428)) ([f318f93](https://github.com/theexperiencecompany/gaia/commit/f318f9345fe1b8a7d77bc6457bf685e4be0453a8))
* **todos:** slow list page and blank first load; auto-complete tracked todos when resolved ([#1303](https://github.com/theexperiencecompany/gaia/issues/1303)) ([d5e66ef](https://github.com/theexperiencecompany/gaia/commit/d5e66efb0ffbb52907d8b3335cd380515b5dfcf3))
* **web:** draw the footer wordmark when a font fallback face errors ([#1246](https://github.com/theexperiencecompany/gaia/issues/1246)) ([8fc1c29](https://github.com/theexperiencecompany/gaia/commit/8fc1c29bbce6eebe4b97694532a195a3fd423e0a))
* **web:** keep analytics headers callable from the server ([#1479](https://github.com/theexperiencecompany/gaia/issues/1479)) ([9f37310](https://github.com/theexperiencecompany/gaia/commit/9f3731055e221ff4faed32bd8269e610533f619d))
* **web:** patch OpenNext for Next 16.4's preview-props manifest ([#1477](https://github.com/theexperiencecompany/gaia/issues/1477)) ([b7e41bd](https://github.com/theexperiencecompany/gaia/commit/b7e41bde0ff71e8c557741d5d23f61a745e16148))
* **web:** populate R2 prerender cache on prod deploy so static detail pages stop 404ing ([#1406](https://github.com/theexperiencecompany/gaia/issues/1406)) ([91e5349](https://github.com/theexperiencecompany/gaia/commit/91e534996083bf817b91627dae9bec57b3eba246))
* **workflows:** open non-preset stored crons in custom schedule mode ([#1344](https://github.com/theexperiencecompany/gaia/issues/1344)) ([cad6095](https://github.com/theexperiencecompany/gaia/commit/cad6095185f8d004a32829132d5de572dc1bc759))
* **workflows:** render ScheduleBuilder tests under a QueryClient with the cron verdict mocked ([330382c](https://github.com/theexperiencecompany/gaia/commit/330382cf9e5c3668c1536d5fc2a6b2e9ad730b77))
* **workflows:** schedule builder tests after server-validated cron ([#1318](https://github.com/theexperiencecompany/gaia/issues/1318)) met custom-mode init ([#1344](https://github.com/theexperiencecompany/gaia/issues/1344)) ([#1347](https://github.com/theexperiencecompany/gaia/issues/1347)) ([330382c](https://github.com/theexperiencecompany/gaia/commit/330382cf9e5c3668c1536d5fc2a6b2e9ad730b77))

## [0.25.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.24.0...web-v0.25.0) (2026-09-14)


### Features

* server owns every mutating analytics event, drop frontend duplicates ([#1227](https://github.com/theexperiencecompany/gaia/issues/1227)) ([676a1a4](https://github.com/theexperiencecompany/gaia/commit/676a1a4647dfcf5cec9adbaba3436f2229d017b9))


### Bug Fixes

* **desktop:** repair splash, window lifecycle and next-server prepare ([#1222](https://github.com/theexperiencecompany/gaia/issues/1222)) ([b677ec0](https://github.com/theexperiencecompany/gaia/commit/b677ec05af08f5f246ebff7d233e6a1eeec70afe))

## [0.24.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.23.0...web-v0.24.0) (2026-09-13)


### Features

* **api,web:** Google Drive connector + attach files to Gmail drafts ([#1185](https://github.com/theexperiencecompany/gaia/issues/1185)) ([cdd1bde](https://github.com/theexperiencecompany/gaia/commit/cdd1bdeeff098850e8e1807432d8a73428bc7ddc))
* **api,web:** tracked-todo notes are files the executor edits directly ([#1215](https://github.com/theexperiencecompany/gaia/issues/1215)) ([a4984f7](https://github.com/theexperiencecompany/gaia/commit/a4984f787a5bcf6c53c344a45f0544f8272fe57e))
* expose custom and device-hosted MCP servers to the agent from chat ([#1208](https://github.com/theexperiencecompany/gaia/issues/1208)) ([9e97335](https://github.com/theexperiencecompany/gaia/commit/9e973359c2da0ec143f23d35daefd65fbb6aa334))
* **workflows:** replay a workflow settled tool calls from a playbook ([#1129](https://github.com/theexperiencecompany/gaia/issues/1129)) ([ec8fc69](https://github.com/theexperiencecompany/gaia/commit/ec8fc6914728448f89e538a52590b585721a08a0))


### Bug Fixes

* **web,api:** fix notifications page bugs — scrollbar, banner dismiss, tabs, flicker, mark-all-read ([#1212](https://github.com/theexperiencecompany/gaia/issues/1212)) ([3f96975](https://github.com/theexperiencecompany/gaia/commit/3f96975aafdb608d9e6dc16ea22c23550270801d))
* **web:** COPY libs/wake-word/package.json in the Docker build ([#1158](https://github.com/theexperiencecompany/gaia/issues/1158)) ([17d2484](https://github.com/theexperiencecompany/gaia/commit/17d2484c1d5b86525cf06d23014e804f7156d7df))
* **web:** drop .npmrc from the Dockerfile COPY — [#1132](https://github.com/theexperiencecompany/gaia/issues/1132) removed it ([6318b66](https://github.com/theexperiencecompany/gaia/commit/6318b66a7a185ac1c6b9345eb3105b4c5bc7d789))
* **web:** drop .npmrc from the Dockerfile COPY ([#1132](https://github.com/theexperiencecompany/gaia/issues/1132) removed it) ([#1153](https://github.com/theexperiencecompany/gaia/issues/1153)) ([6318b66](https://github.com/theexperiencecompany/gaia/commit/6318b66a7a185ac1c6b9345eb3105b4c5bc7d789))
* **web:** enable PostHog session replay with explicit session_recording block ([#1216](https://github.com/theexperiencecompany/gaia/issues/1216)) ([d914063](https://github.com/theexperiencecompany/gaia/commit/d9140635b399223c05c29611200e1b4340012e3f))
* **web:** name the company in the footer and stop the fade covering the headings ([#1192](https://github.com/theexperiencecompany/gaia/issues/1192)) ([de5b8fc](https://github.com/theexperiencecompany/gaia/commit/de5b8fc6220f6f2ddae109fbba16552c0706dacc))
* **web:** point Tailwind [@source](https://github.com/source) globs at the app's node_modules, not the root ([#1162](https://github.com/theexperiencecompany/gaia/issues/1162)) ([f1e7282](https://github.com/theexperiencecompany/gaia/commit/f1e72823b1139189c20278c902affee31f278b4f))
* **web:** reset canvas.md cache when the selected todo changes ([#1179](https://github.com/theexperiencecompany/gaia/issues/1179)) ([d07e605](https://github.com/theexperiencecompany/gaia/commit/d07e605e3997de57997109ec104fa5bd3a4158b9))
* **web:** resolve all react-doctor warnings and gate CI on new findings ([#1075](https://github.com/theexperiencecompany/gaia/issues/1075)) ([4cd465f](https://github.com/theexperiencecompany/gaia/commit/4cd465f6558f46dff9569384185699f2f58b544d))

## [0.23.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.22.0...web-v0.23.0) (2026-08-25)


### Features

* agent-first harness — deterministic e2e testing, direct agent invocation, and a leaner CI ([#877](https://github.com/theexperiencecompany/gaia/issues/877)) ([16d7e7e](https://github.com/theexperiencecompany/gaia/commit/16d7e7e494b54c1188d66024cae3df1b786e4423))
* **agents:** env-configurable custom dev LLM provider for cheap bulk testing ([#891](https://github.com/theexperiencecompany/gaia/issues/891)) ([fc937af](https://github.com/theexperiencecompany/gaia/commit/fc937af608c73148806de742e7ebe1f2f422b18f))
* **agents:** harness reliability, HIL approval fixes, tool discovery, and the permissions + usage UX around them ([#881](https://github.com/theexperiencecompany/gaia/issues/881)) ([dfe4de9](https://github.com/theexperiencecompany/gaia/commit/dfe4de9737952d0e32ea2e16f225f9ff5ef92a0e))
* **analytics:** unify PostHog identity on stable user IDs and add core event capture ([#1007](https://github.com/theexperiencecompany/gaia/issues/1007)) ([45e843d](https://github.com/theexperiencecompany/gaia/commit/45e843d4bb7519a3849a7b1491395b1ba9cc4665))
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
* **lints:** baseline-free suppression governance — every suppression carries its why ([#1066](https://github.com/theexperiencecompany/gaia/issues/1066)) ([ccd693e](https://github.com/theexperiencecompany/gaia/commit/ccd693e8e5af46e3a081327a1ce77eda62cf3193))
* **mobile:** unified streaming tool chain with subagent + HIL visibility, card contract sweep ([#1098](https://github.com/theexperiencecompany/gaia/issues/1098)) ([0924ce2](https://github.com/theexperiencecompany/gaia/commit/0924ce2e77dfab5643e719e379cf7892de33240e))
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
* **api:** drop removed ast aliases so config schema dump works on Python 3.12+ ([#878](https://github.com/theexperiencecompany/gaia/issues/878)) ([beebc92](https://github.com/theexperiencecompany/gaia/commit/beebc92c7b97487dcbc8ff5004932c43b3e45281))
* **api:** gracefully handle Composio NotFoundError for unconnected accounts ([#932](https://github.com/theexperiencecompany/gaia/issues/932)) ([4fa33a4](https://github.com/theexperiencecompany/gaia/commit/4fa33a4b425e91291509ea1fc09a8ca4cfbf8493))
* **bots:** stop truncating replies and losing bubbles; one splitter for message breaks ([#1051](https://github.com/theexperiencecompany/gaia/issues/1051)) ([c542095](https://github.com/theexperiencecompany/gaia/commit/c5420959cecab7a55fdf7f7879aa0fd827189461))
* **chat:** always surface LLM failures in the UI, and stop compounding retries ([#1006](https://github.com/theexperiencecompany/gaia/issues/1006)) ([4f6ae96](https://github.com/theexperiencecompany/gaia/commit/4f6ae96f957c94adfb9c00fb160efa13ff01221c))
* **imessage:** show the number to text instead of an Apple-only deep link ([#1046](https://github.com/theexperiencecompany/gaia/issues/1046)) ([5587baa](https://github.com/theexperiencecompany/gaia/commit/5587baabc36889f077fe17ccb14216f02352b01d))
* **notifications:** honour limit, drop phantom routes, unify the two hooks ([#934](https://github.com/theexperiencecompany/gaia/issues/934)) ([c7f5915](https://github.com/theexperiencecompany/gaia/commit/c7f5915225c759e5f5c959f4356015640fd90aa2))
* **quality:** repair lint errors blocking the PR quality gate ([#870](https://github.com/theexperiencecompany/gaia/issues/870)) ([d4b5605](https://github.com/theexperiencecompany/gaia/commit/d4b56055eb6e3e938f2dd2e85ba36c28f7d2bdce))
* **security:** remediate 192 of 196 Dependabot alerts ([#860](https://github.com/theexperiencecompany/gaia/issues/860)) ([9984705](https://github.com/theexperiencecompany/gaia/commit/99847059fee66f46c6a7f94cd3569047f4eec470))
* **security:** remediate audited SSRF/IDOR/auth/webhook findings across the monorepo ([#848](https://github.com/theexperiencecompany/gaia/issues/848)) ([13f36fc](https://github.com/theexperiencecompany/gaia/commit/13f36fc07485d47b99f68d9e9e8b291d6aa1101c))
* **seo:** single-brand titles, noindex utility pages, honest sitemap signals ([#864](https://github.com/theexperiencecompany/gaia/issues/864)) ([4edde6d](https://github.com/theexperiencecompany/gaia/commit/4edde6d1cb472bda403714d6a71a44db6ffd289d))
* **triggers:** sync all trigger schemas and slugs with live Composio API ([#1096](https://github.com/theexperiencecompany/gaia/issues/1096)) ([88d9a76](https://github.com/theexperiencecompany/gaia/commit/88d9a76a2154f97bcc12c7a7ff055b8c8351420b))
* **web,posthog:** Prevent SecurityError from cross-origin status iframe ([fd0b946](https://github.com/theexperiencecompany/gaia/commit/fd0b946094be71ac9582b991607d933c8864eb64))
* **web,posthog:** Prevent SecurityError from cross-origin status iframe ([#899](https://github.com/theexperiencecompany/gaia/issues/899)) ([073efea](https://github.com/theexperiencecompany/gaia/commit/073efea6feba05f67b188ed91dafdd13760624ca))
* **web:** add iMessage to the Product nav dropdown ([#1060](https://github.com/theexperiencecompany/gaia/issues/1060)) ([dd6b19d](https://github.com/theexperiencecompany/gaia/commit/dd6b19d07ac3dcc7320148f163213513e92530e1))
* **web:** address CodeRabbit feedback on IndexedDB degradation ([6b6e7b4](https://github.com/theexperiencecompany/gaia/commit/6b6e7b4477a571b8dd1647fe0a2c2d601075d6ce))
* **web:** always render a workflow's chosen icon on cards ([#1012](https://github.com/theexperiencecompany/gaia/issues/1012)) ([a607efd](https://github.com/theexperiencecompany/gaia/commit/a607efd01c34e9320d0a8c76515acfcff7697948))
* **web:** canvas.md viewer hit double /api/v1 prefix and always 404'd ([#1078](https://github.com/theexperiencecompany/gaia/issues/1078)) ([bf070ad](https://github.com/theexperiencecompany/gaia/commit/bf070ad7d0d516220582575e8601ae60272e487b))
* **web:** degrade IndexedDB layers to no-ops when the DB can't open ([9a6ede3](https://github.com/theexperiencecompany/gaia/commit/9a6ede3c8945f28f820b105459ab64514664924c))
* **web:** degrade IndexedDB layers to no-ops when the DB can't open ([#892](https://github.com/theexperiencecompany/gaia/issues/892)) ([4fcdb8d](https://github.com/theexperiencecompany/gaia/commit/4fcdb8d9d689ba31254ba82972aacc24fc3bec1a))
* **web:** drop non-first-party exceptions before error reporting ([#893](https://github.com/theexperiencecompany/gaia/issues/893)) ([6994b30](https://github.com/theexperiencecompany/gaia/commit/6994b305632a14dba5132bd1a70019ee265dc439))
* **web:** eliminate React [#418](https://github.com/theexperiencecompany/gaia/issues/418) hydration mismatch in shared Navbar ([#904](https://github.com/theexperiencecompany/gaia/issues/904)) ([1030089](https://github.com/theexperiencecompany/gaia/commit/103008981bce333e1a662fc8a1ac8be77f70ce99))
* **web:** pin pnpm in the web Dockerfile via corepack ([03a94d3](https://github.com/theexperiencecompany/gaia/commit/03a94d3004f88ed936262740806e8f0bbb58002f))
* **web:** pin pnpm in the web Dockerfile via corepack ([#960](https://github.com/theexperiencecompany/gaia/issues/960)) ([7a4db17](https://github.com/theexperiencecompany/gaia/commit/7a4db17e501a64e68d32dc101f58d63ff6083939))
* **web:** recover from stale-asset ChunkLoadError instead of leaving a broken route ([#894](https://github.com/theexperiencecompany/gaia/issues/894)) ([fc4e03f](https://github.com/theexperiencecompany/gaia/commit/fc4e03fd8ae594942a17770c375f4067c04dc45e))
* **web:** stop the infinite RSC prefetch loop on prod landing pages ([#1023](https://github.com/theexperiencecompany/gaia/issues/1023)) ([c36ec1e](https://github.com/theexperiencecompany/gaia/commit/c36ec1e14774f09c4fe997c2374a9082f24821a8))


### Performance Improvements

* **cache:** keep the prompt prefix stable so conversations actually hit the provider cache ([#1025](https://github.com/theexperiencecompany/gaia/issues/1025)) ([a44916d](https://github.com/theexperiencecompany/gaia/commit/a44916ddbf70ef6b1e605d20dcf91eb2049a4264))
* **ci:** PR gate 13.4m→8.9m; parallel gate-safe master docker phase; GHCR registry layer cache ([#1064](https://github.com/theexperiencecompany/gaia/issues/1064)) ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))
* Docker layer cache moves from type=gha to GHCR type=registry ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))


### Reverts

* .next/cache seeding into the docker-web context (9a49586ca + ([46b5ecc](https://github.com/theexperiencecompany/gaia/commit/46b5eccdcd9c7ac114a7bacf482e2a346bd601c2))

## [0.22.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.21.0...web-v0.22.0) (2026-07-03)


### Features

* **agent:** GLM 5.2, dev model selector, harness fixes, skill rendering, OpenUI markdown ([#813](https://github.com/theexperiencecompany/gaia/issues/813)) ([b109509](https://github.com/theexperiencecompany/gaia/commit/b10950968d4927ddfe9eb32660fc8e6d5e1632a2))
* **agents:** harness hardening — visibility, resilience, retention, cache discipline ([#850](https://github.com/theexperiencecompany/gaia/issues/850)) ([bce8cab](https://github.com/theexperiencecompany/gaia/commit/bce8cab39fafa8f79dabacad9f798b862865bef5))
* **chat:** rebuild streaming on a shared turn reducer + per-conversation turn sessions ([#851](https://github.com/theexperiencecompany/gaia/issues/851)) ([de35eb5](https://github.com/theexperiencecompany/gaia/commit/de35eb59e0bf18c70e9eed4888eb2bb22ebcbf07))
* **integrations:** per-host MCP favicon resolution ([#835](https://github.com/theexperiencecompany/gaia/issues/835)) ([190e4d8](https://github.com/theexperiencecompany/gaia/commit/190e4d818f143e63521922c0ff857b5fcd3656ad))
* **integrations:** short, single-use connect links on the frontend domain ([#829](https://github.com/theexperiencecompany/gaia/issues/829)) ([c75fd1e](https://github.com/theexperiencecompany/gaia/commit/c75fd1e33ee4fc4559fc2f1e1251bc46a63a8805))
* **openui:** adopt @openuidev/react-ui, themed to GAIA ([#830](https://github.com/theexperiencecompany/gaia/issues/830)) ([83f392b](https://github.com/theexperiencecompany/gaia/commit/83f392ba569d3ca85d53a99a07b925d0f4810c3b))
* **pricing:** resume checkout after signup for logged-out users ([#809](https://github.com/theexperiencecompany/gaia/issues/809)) ([418de73](https://github.com/theexperiencecompany/gaia/commit/418de73453a29f65bef8550da105396043005e7b))
* **web:** fix marketplace integration detail page (content delivery, tool names, layout) ([#801](https://github.com/theexperiencecompany/gaia/issues/801)) ([bfd7a31](https://github.com/theexperiencecompany/gaia/commit/bfd7a3101892c4d289989e3443bf6def374f8937))
* **workflows:** workflow modal UX redesign ([#819](https://github.com/theexperiencecompany/gaia/issues/819)) ([80c7a75](https://github.com/theexperiencecompany/gaia/commit/80c7a753d2967b1ae601c2c4b814044c4a666fb5))


### Bug Fixes

* **chat:** block send until composer attachments finish uploading ([#806](https://github.com/theexperiencecompany/gaia/issues/806)) ([8420387](https://github.com/theexperiencecompany/gaia/commit/8420387e9c160f242609cd6a483ba3f6d9407be0))
* **chat:** make links legible in user bubbles ([#802](https://github.com/theexperiencecompany/gaia/issues/802)) ([d57402b](https://github.com/theexperiencecompany/gaia/commit/d57402bea392e41c2171e25a105a59896729efb6))
* **chat:** show integration name instead of id in planning task header ([#807](https://github.com/theexperiencecompany/gaia/issues/807)) ([4015d56](https://github.com/theexperiencecompany/gaia/commit/4015d560349dd45255bfd39be8f3692ffe816ebb))
* **desktop:** route to desktop login on logout instead of landing page ([#832](https://github.com/theexperiencecompany/gaia/issues/832)) ([ea2fb8e](https://github.com/theexperiencecompany/gaia/commit/ea2fb8e95cedb3da0df49a2f4ce9f58bbf917b72))
* notification tool schema and ui ([#804](https://github.com/theexperiencecompany/gaia/issues/804)) ([a10f720](https://github.com/theexperiencecompany/gaia/commit/a10f7208adb21f82fa9227447336714bdfef2d9a))
* **web:** expand toasts on hover only ([#853](https://github.com/theexperiencecompany/gaia/issues/853)) ([e8661c7](https://github.com/theexperiencecompany/gaia/commit/e8661c7d17154f3805900907398b54f20f749ceb))
* **web:** keep desktop-only wake-word out of the Cloudflare Worker bu… ([#798](https://github.com/theexperiencecompany/gaia/issues/798)) ([5a92a79](https://github.com/theexperiencecompany/gaia/commit/5a92a796c9e95afbe1738d0e3e3db4ddfb35e5c3))
* **web:** keep desktop-only wake-word out of the Cloudflare Worker bundle ([#796](https://github.com/theexperiencecompany/gaia/issues/796)) ([cdd765a](https://github.com/theexperiencecompany/gaia/commit/cdd765a46bbc5c464c11a143ef7f59d7b29a768e))
* **web:** keep wake-word ONNX runtime off the Cloudflare Workers bundle ([#793](https://github.com/theexperiencecompany/gaia/issues/793)) ([68b4e84](https://github.com/theexperiencecompany/gaia/commit/68b4e84a38b3eaab419b65bf63fff43264614653))
* **web:** publish modal dismiss, redirect to published integration, clear stale connect params ([#814](https://github.com/theexperiencecompany/gaia/issues/814)) ([eb0bdc3](https://github.com/theexperiencecompany/gaia/commit/eb0bdc3fc47d849ff093e162a1f1651316242137))

## [0.21.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.20.0...web-v0.21.0) (2026-06-21)


### Features

* **chat:** queue button + MiniMax M3 hardening, model-thinking tool cards & executor reliability ([#775](https://github.com/theexperiencecompany/gaia/issues/775)) ([1ac6fb4](https://github.com/theexperiencecompany/gaia/commit/1ac6fb4af3c6d8a9589f828afb4a8c80f806c23a))
* **desktop:** Hey GAIA wake word + Siri-style assistant popup ([#746](https://github.com/theexperiencecompany/gaia/issues/746)) ([89f97e5](https://github.com/theexperiencecompany/gaia/commit/89f97e55b2b06316b0bc2d7bbffe7295e4b1b4bb))
* **skills:** user skills management in settings ([#784](https://github.com/theexperiencecompany/gaia/issues/784)) ([f05c848](https://github.com/theexperiencecompany/gaia/commit/f05c848346300c589ac3b995ba7f4fe8a0f90a4e))
* **voice:** real-time voice mode with LiveKit, observability, and voice selection ([#733](https://github.com/theexperiencecompany/gaia/issues/733)) ([6c0d212](https://github.com/theexperiencecompany/gaia/commit/6c0d2123600079daf6fc64e5f26e87f4891a2498))


### Bug Fixes

* address CodeRabbit & SonarQube feedback on develop (PR [#774](https://github.com/theexperiencecompany/gaia/issues/774)) ([#785](https://github.com/theexperiencecompany/gaia/issues/785)) ([397cbe2](https://github.com/theexperiencecompany/gaia/commit/397cbe2bf7da081b090550a4fcfe5a834cfbe762))
* **agents:** agent prompt clarity — OpenUI reliability, result surfacing, orchestration discipline ([#776](https://github.com/theexperiencecompany/gaia/issues/776)) ([1846fd7](https://github.com/theexperiencecompany/gaia/commit/1846fd75cc62f1db92d3a399dd826b3e4eb3ac8c))
* **download:** resolve desktop release via API so buttons download directly ([#787](https://github.com/theexperiencecompany/gaia/issues/787)) ([a105c99](https://github.com/theexperiencecompany/gaia/commit/a105c9953f806cadcf8161ec5b9bafd4ceb55b72))
* implement responsive design for landing and pricing pages ([#779](https://github.com/theexperiencecompany/gaia/issues/779)) ([4b5a5a2](https://github.com/theexperiencecompany/gaia/commit/4b5a5a2ed24f295166111c4397ce43c4616055e0))
* **landing:** truncate memory bento caption to one line ([#769](https://github.com/theexperiencecompany/gaia/issues/769)) ([863b028](https://github.com/theexperiencecompany/gaia/commit/863b0282a7684db4157e8547f04d14961896fdb9))
* **mcp:** migrate OAuth to official SDK, fix auth detection/DCR, repair marketplace data + post-connect UX ([#782](https://github.com/theexperiencecompany/gaia/issues/782)) ([8b86ae7](https://github.com/theexperiencecompany/gaia/commit/8b86ae76adb26d694560b8f8a182c01e8a66f468))
* **sandbox:** repair lifecycle, native files API, harden coding tools ([#758](https://github.com/theexperiencecompany/gaia/issues/758)) ([347b2a4](https://github.com/theexperiencecompany/gaia/commit/347b2a43e4d59ce2bbc134481e68536749eb1e3d))
* **web:** resolve Ahrefs SEO audit issues ([#761](https://github.com/theexperiencecompany/gaia/issues/761)) ([1e75e6b](https://github.com/theexperiencecompany/gaia/commit/1e75e6bad7d7a88dade219409d88bf17ac827275))

## [0.20.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.19.0...web-v0.20.0) (2026-06-14)


### Features

* custom local memory engine replacing mem0 ([#750](https://github.com/theexperiencecompany/gaia/issues/750)) ([11948ea](https://github.com/theexperiencecompany/gaia/commit/11948eacbf4fe9115e058ef13aef0e2fb5ef19cd))

## [0.19.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.18.0...web-v0.19.0) (2026-06-12)


### Features

* add integration-aware chips to workflow modal ([#664](https://github.com/theexperiencecompany/gaia/issues/664)) ([b47d0e1](https://github.com/theexperiencecompany/gaia/commit/b47d0e1ccffa3d5946404d222c1c8bc81509bbf9))
* Add What's New to Sidebar & update SettingsMenu & Release notes ([#612](https://github.com/theexperiencecompany/gaia/issues/612)) ([8abddbf](https://github.com/theexperiencecompany/gaia/commit/8abddbf0e77b9ce9b17f687eed0d4ca0a5ebf9ef))
* added sandbox environment ([#687](https://github.com/theexperiencecompany/gaia/issues/687)) ([e70572e](https://github.com/theexperiencecompany/gaia/commit/e70572ef010c5ea2739ba23bb9d61ae91069e461))
* **api:** add GAIA self-knowledge subagent ([#661](https://github.com/theexperiencecompany/gaia/issues/661)) ([8e456e5](https://github.com/theexperiencecompany/gaia/commit/8e456e5aae33d3b58d2afaa97ad5d10330c44848))
* **api:** add notification agent tools ([#662](https://github.com/theexperiencecompany/gaia/issues/662)) ([82ca761](https://github.com/theexperiencecompany/gaia/commit/82ca761b59df444dcfc5dca5c250e945621f2420))
* **bots:** WhatsApp + Telegram media & voice support, with cross-cutting bot and API fixes ([#688](https://github.com/theexperiencecompany/gaia/issues/688)) ([80c67cc](https://github.com/theexperiencecompany/gaia/commit/80c67cc388403860b457674b7519c29903bc151c))
* deliver agent-generated files to bot users + docgen skill migration ([#734](https://github.com/theexperiencecompany/gaia/issues/734)) ([b71c062](https://github.com/theexperiencecompany/gaia/commit/b71c062054c62e6809651081c858d9bb9b484928))
* **gaia-task:** Phase 0 — GaiaTask foundation with VFS, 6 agent tools, and context injection ([#573](https://github.com/theexperiencecompany/gaia/issues/573)) ([e2f70bd](https://github.com/theexperiencecompany/gaia/commit/e2f70bd6cde8fc5d4fd53e43a76e204f8a624bcd))
* improve quick actions and seed community workflows ([#666](https://github.com/theexperiencecompany/gaia/issues/666)) ([575d5ca](https://github.com/theexperiencecompany/gaia/commit/575d5caf3d218ea54827dc5a7f157fb4a6906ed3))
* iPhone chat demo for platforms section in landing page ([#680](https://github.com/theexperiencecompany/gaia/issues/680)) ([67d45fc](https://github.com/theexperiencecompany/gaia/commit/67d45fc37af53ed16146340e07ecc3245f4e4bbd))
* **landing:** update pricing, contact, navbar, and bots showcase ([#641](https://github.com/theexperiencecompany/gaia/issues/641)) ([9b12528](https://github.com/theexperiencecompany/gaia/commit/9b12528ea5d8a7245a6c25cdde1c02853c4a8185))
* **navbar:** refactor context menu items and list items component ([#632](https://github.com/theexperiencecompany/gaia/issues/632)) ([00ef252](https://github.com/theexperiencecompany/gaia/commit/00ef252df628a4931982a13616eee1cb4b63c6d4))
* **onboarding:** revamp flow with backend intelligence pipeline and card reveal sequence ([#580](https://github.com/theexperiencecompany/gaia/issues/580)) ([23ed293](https://github.com/theexperiencecompany/gaia/commit/23ed2935e956070d9f7eb77423386e264502a349))
* **openui:** add TextDocument component with HeroUI integration ([#634](https://github.com/theexperiencecompany/gaia/issues/634)) ([e8ef248](https://github.com/theexperiencecompany/gaia/commit/e8ef248ee01ae7cd2fd83fbe810e9b47d1bea3cb))
* **openui:** extend component library, add MapBlock, fix action wiring and rendering ([#653](https://github.com/theexperiencecompany/gaia/issues/653)) ([c181998](https://github.com/theexperiencecompany/gaia/commit/c181998eea5f44fd1365f3ab0583f361f466a69f))
* per-integration custom instructions + operational self-knowledge skills ([#728](https://github.com/theexperiencecompany/gaia/issues/728)) ([92c87ff](https://github.com/theexperiencecompany/gaia/commit/92c87ff2fdda9db8e9af25cf030be1d4d7a25064))
* Redesign chat UI, remove clutter, and enhance performance ([#678](https://github.com/theexperiencecompany/gaia/issues/678)) ([af70ebf](https://github.com/theexperiencecompany/gaia/commit/af70ebfdccc2e85230e6cb84c4ca3270b048d381))
* self-hosted Langfuse alongside LangSmith ([#720](https://github.com/theexperiencecompany/gaia/issues/720)) ([570729b](https://github.com/theexperiencecompany/gaia/commit/570729b478d8388d3bc98ddc9b965b8a3dbc7745))
* show related workflows on integration pages ([#665](https://github.com/theexperiencecompany/gaia/issues/665)) ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **wake-word:** cross-platform 'Hey GAIA' on-device detection ([#689](https://github.com/theexperiencecompany/gaia/issues/689)) ([413a39b](https://github.com/theexperiencecompany/gaia/commit/413a39b03db2fd63c6d296a3e9ecbe23f7dd9d32))
* **web:** add llms.txt via next-llms-txt ([#648](https://github.com/theexperiencecompany/gaia/issues/648)) ([1378420](https://github.com/theexperiencecompany/gaia/commit/13784204912b7ed6d95c4623d93647678c6e7096))
* **web:** add runtime API URL injection for Docker preview environments ([141fbf9](https://github.com/theexperiencecompany/gaia/commit/141fbf9126663ff9683840634140dd0f7d6c5e51))
* **web:** add Rybbit analytics with deferred load ([#721](https://github.com/theexperiencecompany/gaia/issues/721)) ([be185ec](https://github.com/theexperiencecompany/gaia/commit/be185ec1d7e985d2d66a48e0eb80fb82db54e200))
* **web:** add What's New feature with RSS-powered sidebar card and settings timeline ([1fcd722](https://github.com/theexperiencecompany/gaia/commit/1fcd72281692e86e6c98d56de7f774d7a8cc8b5d))
* **web:** consume @heygaia/chat-ui from apps/web + lockfile sync ([6921cfe](https://github.com/theexperiencecompany/gaia/commit/6921cfeefea1148eba0aad73b22b87d87f94d56e))
* **web:** landing page copy, navbar, and comparison grid overhaul ([#674](https://github.com/theexperiencecompany/gaia/issues/674)) ([7e2062d](https://github.com/theexperiencecompany/gaia/commit/7e2062da2ba0f5c9a3fc082bf8abc061c8348f36))
* **web:** migrate to Cloudflare Workers via @opennextjs/cloudflare ([ffa2112](https://github.com/theexperiencecompany/gaia/commit/ffa211288cce1093dfced7062d3dc97e83885c10))
* **web:** more bundle cuts — tiptap split, Sentry tracing pruned, LazyMotion strict ([8259808](https://github.com/theexperiencecompany/gaia/commit/8259808b152558370f307befa7235163ea572fc7))
* **web:** redesign What's New timeline with shadcn-style layout ([9c69bcf](https://github.com/theexperiencecompany/gaia/commit/9c69bcf9842f779bc829e171e18992dcf74a1a45))
* **web:** show link previews with favicons in todo titles ([#659](https://github.com/theexperiencecompany/gaia/issues/659)) ([7faac3d](https://github.com/theexperiencecompany/gaia/commit/7faac3de979093d5cfcb34109030068a46ae9743))
* **web:** voice gradient demo + auth UI & dev-route refactors ([#685](https://github.com/theexperiencecompany/gaia/issues/685)) ([0e370c1](https://github.com/theexperiencecompany/gaia/commit/0e370c170625c338c9b5eb37ca82963c5e16ba35))


### Bug Fixes

* address CodeRabbit review — XSS, timeout, lint rules, config ([939df16](https://github.com/theexperiencecompany/gaia/commit/939df1658a7f93d3f3fb968c07e9b9961af8845b))
* **api,web:** return 403 for disconnected integrations so logged-in users aren't shown the login modal ([#741](https://github.com/theexperiencecompany/gaia/issues/741)) ([6a8803b](https://github.com/theexperiencecompany/gaia/commit/6a8803b62a7e03c2fedffd20d2b70a12777a9b1d))
* **api:** defensive guard on creator lookup for non-OID created_by ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **api:** persistent MCP sessions, transparent reconnect, instant OAuth ([#719](https://github.com/theexperiencecompany/gaia/issues/719)) ([3edc28d](https://github.com/theexperiencecompany/gaia/commit/3edc28d7fb97ab0bdc6b46f6aca9fcf4b4c74395))
* Broken streaming race condition & grafana config ([#618](https://github.com/theexperiencecompany/gaia/issues/618)) ([8d02304](https://github.com/theexperiencecompany/gaia/commit/8d02304944b68c2db895be097140c946f69a836c))
* notifications, workflow execution & recurrence, tracked todos, Composio 1.0, calendar & chat-UI ([#736](https://github.com/theexperiencecompany/gaia/issues/736)) ([72ce1f0](https://github.com/theexperiencecompany/gaia/commit/72ce1f0fdb8ee3875f23c2d4ef63b4e97f5e7381))
* onboarding redirect loop and align 409 error handling ([#631](https://github.com/theexperiencecompany/gaia/issues/631)) ([53fbd76](https://github.com/theexperiencecompany/gaia/commit/53fbd76973cf915f1d8d0e23d990b292a2c632e0))
* **onboarding:** align 409 error shape and sync query cache on conflict ([224a07a](https://github.com/theexperiencecompany/gaia/commit/224a07a8e5cd7e6981262c9870724efcfbef86a3))
* **onboarding:** prevent post-completion redirect loop ([d050448](https://github.com/theexperiencecompany/gaia/commit/d0504488e4c28ecfb3c769225d55ab62d3723e3c))
* **onboarding:** prevent post-completion redirect loop ([#630](https://github.com/theexperiencecompany/gaia/issues/630)) ([a085792](https://github.com/theexperiencecompany/gaia/commit/a0857921a98466f5d3e5958a3beb96d44a26f671))
* platform-aware markdown formatting and OpenUI gating ([#647](https://github.com/theexperiencecompany/gaia/issues/647)) ([82de0e2](https://github.com/theexperiencecompany/gaia/commit/82de0e205b466784d3d4d20de4f1715a7ecc7f02))
* resolve PR [#618](https://github.com/theexperiencecompany/gaia/issues/618) review comments ([#619](https://github.com/theexperiencecompany/gaia/issues/619)) ([04d07e9](https://github.com/theexperiencecompany/gaia/commit/04d07e998e9ff76a4f2b89b485b6c5dca7002c9f))
* resolve streaming race condition and missing UI messages ([#617](https://github.com/theexperiencecompany/gaia/issues/617)) ([72c26e0](https://github.com/theexperiencecompany/gaia/commit/72c26e0ecfc2880404f561ac99b4934b74e6bcb9))
* **security:** patch 6 high-confidence vulnerabilities from audit ([#656](https://github.com/theexperiencecompany/gaia/issues/656)) ([a24cf7d](https://github.com/theexperiencecompany/gaia/commit/a24cf7d1d0c8d037f23457da23450e76916ca11b))
* **sitemap:** replace workflowApi with direct fetch to fix 405 on child sitemaps ([#616](https://github.com/theexperiencecompany/gaia/issues/616)) ([8e46df1](https://github.com/theexperiencecompany/gaia/commit/8e46df1ddba31fde8281822d5c6615a4b22a5ab8))
* **sonar:** resolve SonarQube quality-gate findings for develop→master ([#738](https://github.com/theexperiencecompany/gaia/issues/738)) ([af0be97](https://github.com/theexperiencecompany/gaia/commit/af0be97dcebf3ef7f307d4172123aa47a4c8905a))
* **web:** address CodeRabbit review on What's New feature ([#613](https://github.com/theexperiencecompany/gaia/issues/613)) ([8f4dc4d](https://github.com/theexperiencecompany/gaia/commit/8f4dc4d8915ffce46dd06e49b6cb018e96dd542a))
* **web:** alias node: built-ins in Turbopack to fix Windows standalone build ([#645](https://github.com/theexperiencecompany/gaia/issues/645)) ([837e0f4](https://github.com/theexperiencecompany/gaia/commit/837e0f40e35c8faebe4cfba458e72a5a5694769f))
* **web:** bump Turbopack root for worktrunk worktrees ([9e5f0a5](https://github.com/theexperiencecompany/gaia/commit/9e5f0a5cb6584c31c991f571df0efaa2cf3e5681))
* **web:** fix What's New card dismiss not working ([8ef8938](https://github.com/theexperiencecompany/gaia/commit/8ef89383555eb14c5be0fe43cd5b7c46c6055e6c))
* **web:** increase Recent updates label size and tighten timeline spacing ([c2a7141](https://github.com/theexperiencecompany/gaia/commit/c2a71411d51ec6381486372a4903b4f542f3b30a))
* **web:** make server-side SSG builds compile cleanly ([#722](https://github.com/theexperiencecompany/gaia/issues/722)) ([62fca87](https://github.com/theexperiencecompany/gaia/commit/62fca87e3d8a81130ec02b3b2797b4fd6b4519ca))
* **web:** patch placeholder URL in prerendered HTML + RSC + required-server-files.json ([#718](https://github.com/theexperiencecompany/gaia/issues/718)) ([c8d74f3](https://github.com/theexperiencecompany/gaia/commit/c8d74f32b75dce0f36c2694ae8fc15a966f6189b))
* **web:** pin @opennextjs/cloudflare to 1.17.1 and sync lockfile ([fc24839](https://github.com/theexperiencecompany/gaia/commit/fc24839173d330a1aaa4aa39b2ef520010f849d4))
* **web:** resolve download URLs to latest desktop release ([#684](https://github.com/theexperiencecompany/gaia/issues/684)) ([d9f44de](https://github.com/theexperiencecompany/gaia/commit/d9f44de23fd36a015c26aa0af9d8e98735ecb75d))
* **web:** scope Cloudflare image loader to CF builds so staging/Electron images work ([#745](https://github.com/theexperiencecompany/gaia/issues/745)) ([e85e8c3](https://github.com/theexperiencecompany/gaia/commit/e85e8c37be7077f9151ff79eb8aca63257e1ac1f))
* **web:** show user timezone in workflow card schedule chips ([#660](https://github.com/theexperiencecompany/gaia/issues/660)) ([11f7fea](https://github.com/theexperiencecompany/gaia/commit/11f7feae11f6d371f2d7d0267dd6a87c3a9bf2af))
* **web:** skip use-case workflows with non-string slug in generateStaticParams ([708b127](https://github.com/theexperiencecompany/gaia/commit/708b127d4e9df59fc267c27d33f579ba1b7bb67a))
* **web:** stop routing remote images through Cloudflare cdn-cgi resizer ([#752](https://github.com/theexperiencecompany/gaia/issues/752)) ([df068f0](https://github.com/theexperiencecompany/gaia/commit/df068f06bfd0b62aeb14133f229acc2ac0ce53e6))
* **web:** unblock Cloudflare deploy + enable static prerendering ([#675](https://github.com/theexperiencecompany/gaia/issues/675)) ([5a014a4](https://github.com/theexperiencecompany/gaia/commit/5a014a479f43501291092c2a01c781afccd076e1))
* **web:** use [@chat-ui](https://github.com/chat-ui) tsconfig path alias instead of @heygaia/chat-ui name ([f01380f](https://github.com/theexperiencecompany/gaia/commit/f01380fdca78e4b78cf00817e95027eeac49f2aa))
* **workflows:** consistent creator avatar across cards and detail pages ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))
* **workflows:** make slug the canonical identifier for public workflows ([5c2fdf0](https://github.com/theexperiencecompany/gaia/commit/5c2fdf088b433be67bfae9f6de6ef35865b2089f))


### Performance Improvements

* **landing:** improve performance of DemoSidebar and demo animations ([#640](https://github.com/theexperiencecompany/gaia/issues/640)) ([cfbaa61](https://github.com/theexperiencecompany/gaia/commit/cfbaa61447934a725fce56b99d582aa77ba477f0))
* Optimise landing page, reduce memory & workers, added more Evals & TextContent in OpenUI ([#638](https://github.com/theexperiencecompany/gaia/issues/638)) ([dbcecde](https://github.com/theexperiencecompany/gaia/commit/dbcecde79e0c6909a5d255a803f5337f0446cd3c))
* **web:** fix landing SSR bailout + Cloudflare/OpenNext deploy + LCP 6s→0.47s ([#740](https://github.com/theexperiencecompany/gaia/issues/740)) ([b94b51a](https://github.com/theexperiencecompany/gaia/commit/b94b51af387272583dcf546d6bd7b2adaa603104))
* **web:** shrink landing critical path and defer non-essential scripts ([#635](https://github.com/theexperiencecompany/gaia/issues/635)) ([d1e1e65](https://github.com/theexperiencecompany/gaia/commit/d1e1e6589cd7ad092e1c0d2b528831b31c9e16d6))

## [0.18.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.17.0...web-v0.18.0) (2026-04-05)


### Features

* Add custom integration tools to gather context ([#534](https://github.com/theexperiencecompany/gaia/issues/534)) ([e256633](https://github.com/theexperiencecompany/gaia/commit/e256633270452e43e53acf2dcdd6bfca5b4bb0ec))
* add StatusBanner component and integrate it into MainLayout; improve integration sorting logic ([454f74c](https://github.com/theexperiencecompany/gaia/commit/454f74c3bca32b3766cd1253bc0677af255b1efe))
* added support for artifacts ([#547](https://github.com/theexperiencecompany/gaia/issues/547)) ([bf95597](https://github.com/theexperiencecompany/gaia/commit/bf95597efedb2ab1dd9f87ee9d5c9e4df13aaaff))
* **analytics:** add PostHog analytics to bots and CLI ([8d799ef](https://github.com/theexperiencecompany/gaia/commit/8d799ef56f0f789f9ceb660ae0f6ab2eb01bb518))
* **analytics:** audit and wire up all PostHog events, remove wrapper abstractions ([61bca75](https://github.com/theexperiencecompany/gaia/commit/61bca759fdbd0c52d1184e8da6600baead7c10e2))
* **ci:** Dagger integration test overhaul — real-service tests + CI hardening ([#591](https://github.com/theexperiencecompany/gaia/issues/591)) ([7736c39](https://github.com/theexperiencecompany/gaia/commit/7736c3957b73b51e9e47291836c61a6f03e750bd))
* Create Pricing Page with updated plans and descriptions, including new features and improved layout ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* Deep research tool, free-tier search fallbacks, and rate limit UI ([#530](https://github.com/theexperiencecompany/gaia/issues/530)) ([8e00025](https://github.com/theexperiencecompany/gaia/commit/8e00025a422426fa36e82e6a6e59f719e5c8e702))
* **docs:** Mintlify changelog with comprehensive release notes ([#592](https://github.com/theexperiencecompany/gaia/issues/592)) ([fb75acd](https://github.com/theexperiencecompany/gaia/commit/fb75acd59b2407616e61146a5b5bfc2509065315))
* Enhance calendar event creation with attendee and Google Meet support, and refactor meeting invite skills. ([dd2100c](https://github.com/theexperiencecompany/gaia/commit/dd2100cb5d330a2d948a5a756f1f905309bb1b91))
* enhance UI components with animations and layout adjustments; improve responsiveness and accessibility ([a614c3d](https://github.com/theexperiencecompany/gaia/commit/a614c3d89b8e5bdea12ed39697ebb37f3a5630b2))
* founders use case landing pages ([#546](https://github.com/theexperiencecompany/gaia/issues/546)) ([74e0521](https://github.com/theexperiencecompany/gaia/commit/74e0521572d0839868dca6e16601dc73f919be91))
* implement MCP Apps Builder ([#533](https://github.com/theexperiencecompany/gaia/issues/533)) ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* Implement new Install Page for GAIA CLI with interactive code blocks and installation methods ([#535](https://github.com/theexperiencecompany/gaia/issues/535)) ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* **landing:** /features grid + /features/[slug] — 30 features, 30 animated demos ([#585](https://github.com/theexperiencecompany/gaia/issues/585)) ([e2b089f](https://github.com/theexperiencecompany/gaia/commit/e2b089fc7a282c4998b61650b2145a4dd3db1e71))
* **marketplace:** add native integrations to marketplace page ([#556](https://github.com/theexperiencecompany/gaia/issues/556)) ([1952869](https://github.com/theexperiencecompany/gaia/commit/1952869887ab744fda2122b87bed23b1212b48b8))
* OpenUI Lang integration for generative UI rendering ([#554](https://github.com/theexperiencecompany/gaia/issues/554)) ([5652824](https://github.com/theexperiencecompany/gaia/commit/5652824752cedad9ea8b76d59b01310b8724653d))
* Scale programmatic SEO — 100 comparisons, 181 glossary terms, 240+ integration combos ([#549](https://github.com/theexperiencecompany/gaia/issues/549)) ([6073770](https://github.com/theexperiencecompany/gaia/commit/6073770f095a6de0dbc4aac64e4ab0693d8888df))
* **web:** add Open action button to workflow generated toast ([7209316](https://github.com/theexperiencecompany/gaia/commit/72093164e15888f95cbdf1dac2059635568249ed))
* **whatsapp:** integrate WhatsApp via Kapso ([#581](https://github.com/theexperiencecompany/gaia/issues/581)) ([c870d16](https://github.com/theexperiencecompany/gaia/commit/c870d16ef63cc103c6ce465cf029f17b449c91a3))


### Bug Fixes

* Add new wallpaper image for enhanced visual appeal on the pricing page ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* Adjust Final Section layout for better visual hierarchy and responsiveness ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* **analytics:** address PR [#579](https://github.com/theexperiencecompany/gaia/issues/579) review comments ([5461a05](https://github.com/theexperiencecompany/gaia/commit/5461a05a253a19713d042a7dd7d4ad458ada1d16))
* **analytics:** fix all review issues ([2b6f2a5](https://github.com/theexperiencecompany/gaia/commit/2b6f2a5ecec1325bc4b0d8fd241a9ec264a78c0a))
* **api:** align builtin skill tool slugs with Composio inventory ([#527](https://github.com/theexperiencecompany/gaia/issues/527)) ([095cfaa](https://github.com/theexperiencecompany/gaia/commit/095cfaaabb7269507dbbb7525ac01127ede95825))
* **comms,toast:** content-length prompt rules and toast title overflow ([d5f7f8b](https://github.com/theexperiencecompany/gaia/commit/d5f7f8bbaa35040ca131f2a544f51d50b39175c8))
* Enhance Footer component with new background image and improved styling ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* enhance integration sorting and category ordering during search ([6266cf9](https://github.com/theexperiencecompany/gaia/commit/6266cf9fbebb4acfa450dd659f01142f6224200d))
* **features:** update code execution demo and fix keyboard listener ([#588](https://github.com/theexperiencecompany/gaia/issues/588)) ([d510abe](https://github.com/theexperiencecompany/gaia/commit/d510abe7c42138426e0c4ee461d08d7c666660d8))
* Improve error handling and logging in subagent tool invocation; enhance research tool depth validation; update token management error logging; refine search utility URL validation ([#536](https://github.com/theexperiencecompany/gaia/issues/536)) ([d34b0ae](https://github.com/theexperiencecompany/gaia/commit/d34b0ae0cf1ceb045fe4ad82873bb038f0884ec7))
* Improve Pricing Cards layout for better responsiveness and user experience ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* **mcp-sandbox-proxy:** enhance parent origin detection for postMessage ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* **MCPAppRenderer:** improve error handling and adjust app height for better layout ([2df1ad1](https://github.com/theexperiencecompany/gaia/commit/2df1ad18780a527c5a953f83652c1e1d7f6b6453))
* **payment:** allow customers to edit billing address country in payments ([#597](https://github.com/theexperiencecompany/gaia/issues/597)) ([fa983c1](https://github.com/theexperiencecompany/gaia/commit/fa983c15eae6fb931a3a3aa8ad94276677ebb8d2))
* Refactor Comparison Table to improve feature descriptions and layout consistency ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* **seo:** sitemap fixes and human-readable slugs ([#562](https://github.com/theexperiencecompany/gaia/issues/562)) ([38a8e94](https://github.com/theexperiencecompany/gaia/commit/38a8e94389d3fdbcd4c024c11bfdf53aa278daca))
* update Postgres image to version 18-alpine ([#543](https://github.com/theexperiencecompany/gaia/issues/543)) ([4d1d5df](https://github.com/theexperiencecompany/gaia/commit/4d1d5dfbbbb0d0dab5c82687489817042e0a3a18))
* Update Pricing Card component to streamline pricing display and button interactions ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* Update Pricing Modal to enhance user experience with trust messaging and improved layout ([eafb920](https://github.com/theexperiencecompany/gaia/commit/eafb920d03307b5cb77863cb48a1743bf77b8c21))
* **web:** close sidebar reliably when deleting last todo in filtered view ([b801cb1](https://github.com/theexperiencecompany/gaia/commit/b801cb188c8c665754337cd4a8a9777961d5a60e))


### Performance Improvements

* remove barrel exports for faster HMR and build times ([#569](https://github.com/theexperiencecompany/gaia/issues/569)) ([70388ff](https://github.com/theexperiencecompany/gaia/commit/70388ffb681f6910e11dfae8d005825ceee4285e))
* **todos:** Comprehensive performance and UX improvements ([#566](https://github.com/theexperiencecompany/gaia/issues/566)) ([cf5f7d4](https://github.com/theexperiencecompany/gaia/commit/cf5f7d49665da38ebf014efae6c24237df8e3121))
* Vercel React best practices — 127 files, 62 rules ([#563](https://github.com/theexperiencecompany/gaia/issues/563)) ([899ea36](https://github.com/theexperiencecompany/gaia/commit/899ea3666cdccc95d282f2e921b7be639ffeaf36))

## [0.17.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.16.0...web-v0.17.0) (2026-02-27)


### Features

* add scripts for analyzing SSR chunks and handler detail, update .gitignore, and enhance wrangler configuration ([6c1d7e7](https://github.com/theexperiencecompany/gaia/commit/6c1d7e7f7889c11741dee686dd27463361674e21))
* enhance layout structure with new provider components and improve timezone utilities ([ee5e986](https://github.com/theexperiencecompany/gaia/commit/ee5e986fb98e9da5062e01ca43ba7b0b4cc5e34a))
* enhance workflow creation and error handling; update dependencies and clean up code ([32e7c96](https://github.com/theexperiencecompany/gaia/commit/32e7c960737f2884463a3b4191acafbff158b405))
* enhance workflow creation and update error handling, improve protocol registration, and add auth redirecting support ([ca47821](https://github.com/theexperiencecompany/gaia/commit/ca47821533ff0046af48ea776dc55776eca69e28))
* enhance workflow prompts and descriptions for improved clarity and functionality ([9db8395](https://github.com/theexperiencecompany/gaia/commit/9db8395b5b442ec4b34135d3e3d9c50c048e0528))
* implement getServerApiBaseUrl for consistent API base URL handling across components ([0309da4](https://github.com/theexperiencecompany/gaia/commit/0309da493c315c42891a54f4e1c2547dded00aaf))
* Implement system workflows for Gmail and Google Calendar integrations ([#503](https://github.com/theexperiencecompany/gaia/issues/503)) ([ff90689](https://github.com/theexperiencecompany/gaia/commit/ff906890d7629ecdd3107b8563b76ba804a48ca4))
* Implement Vercel Web Analytics for Next.js ([#518](https://github.com/theexperiencecompany/gaia/issues/518)) ([647dd49](https://github.com/theexperiencecompany/gaia/commit/647dd49f90737f80d45b5728a814c079982c19ec))
* langchain middleware implementation, VFS and skills support ([#515](https://github.com/theexperiencecompany/gaia/issues/515)) ([65d1fde](https://github.com/theexperiencecompany/gaia/commit/65d1fde5bdc988bea0ce617a5994483b076262b6))
* optimize Docker images, prune unused API deps, fix landing timezone ([1fc1a46](https://github.com/theexperiencecompany/gaia/commit/1fc1a464e691a7db85937db64b7ebf1b2fdd1c21))
* optimize Docker images, prune unused API deps, fix landing timezone ([#524](https://github.com/theexperiencecompany/gaia/issues/524)) ([5acd831](https://github.com/theexperiencecompany/gaia/commit/5acd8313e1067a22da66d5bb90dcf2ff545ae9b7))
* reintroduce useOAuthSuccessToast in GlobalInterceptor for global OAuth handling ([0f53f26](https://github.com/theexperiencecompany/gaia/commit/0f53f264aa4807f3032b447722319a196f54b432))
* Revamp desktop application startup with deep linking, splash screen, auto-updater, and modular window management. ([4a5687c](https://github.com/theexperiencecompany/gaia/commit/4a5687c5855e0a6dd5a9281b1bc98fcdef8850a9))
* Revamp desktop application with deep linking, splash screen, and modular window management ([#520](https://github.com/theexperiencecompany/gaia/issues/520)) ([78882df](https://github.com/theexperiencecompany/gaia/commit/78882df035643bea672b14eefc0113cfcc7f1df3))
* **workflows:** split display description and execution prompt ([#504](https://github.com/theexperiencecompany/gaia/issues/504)) ([adf2494](https://github.com/theexperiencecompany/gaia/commit/adf2494a19548ff3cb0a13a1ce250a69ef13e5ad))
* **workflows:** split display description and execution prompt ([#504](https://github.com/theexperiencecompany/gaia/issues/504)) ([#516](https://github.com/theexperiencecompany/gaia/issues/516)) ([8520838](https://github.com/theexperiencecompany/gaia/commit/85208383971d7ea35ff3fe11026cef34ca6b06b1))


### Bug Fixes

* Adjust ownership and permissions in Dockerfiles for better user access ([99637d6](https://github.com/theexperiencecompany/gaia/commit/99637d68c58cff970b7e7f3fbd9c1f38712ea109))
* **ci:** added build to cloudflare deploy and preview commands ([c53893e](https://github.com/theexperiencecompany/gaia/commit/c53893e1e3dfcef0c54c75f3d89f3f03ed436e7f))
* enhance desktop server shutdown reliability, update splash screen appearance, and refine login UI styling. ([6934f06](https://github.com/theexperiencecompany/gaia/commit/6934f06586269a5ab4b64101977fd79513d876f1))
* refactor base URL handling to use siteConfig for consistency ([395953c](https://github.com/theexperiencecompany/gaia/commit/395953c4f13d73be76a42d272930cca7c161c2cf))
* replace Icon components with Chevron for better consistency in C… ([#509](https://github.com/theexperiencecompany/gaia/issues/509)) ([d338e85](https://github.com/theexperiencecompany/gaia/commit/d338e8509f2d9d9f1a5ab5c29f2c2fa0d545723b))
* replace Icon components with Chevron for better consistency in Calendar and DateTimePicker ([30f94e3](https://github.com/theexperiencecompany/gaia/commit/30f94e35d450625666d453554a2a2b747b468e93))
* Set ownership for copied files in Dockerfile to improve security and access ([11d925c](https://github.com/theexperiencecompany/gaia/commit/11d925c9e299b0c935677047a182ede0c9beea1c))
* simplify deploy and preview scripts in package.json ([95698c6](https://github.com/theexperiencecompany/gaia/commit/95698c68afc865e1a301cb9a6991cd5efd74c991))
* update package dependencies and add new cloudflare config files ([#507](https://github.com/theexperiencecompany/gaia/issues/507)) ([ae0fccd](https://github.com/theexperiencecompany/gaia/commit/ae0fccd9853ad0582b491e9a2f5d5f6e06faa136))
* update package dependencies and add new cloudflare configuration files ([7ff4a3c](https://github.com/theexperiencecompany/gaia/commit/7ff4a3c1b189ff59573928d94925afeb1a761214))
* **web-seo:** consolidate crawl/index signals and remove SEO drift  ([#505](https://github.com/theexperiencecompany/gaia/issues/505)) ([0c91ec5](https://github.com/theexperiencecompany/gaia/commit/0c91ec55c31b500deec1ae751ce1b61b47b583b3))
* Wrap Navbar and main content in LazyMotionProvider ([#523](https://github.com/theexperiencecompany/gaia/issues/523)) ([43503a5](https://github.com/theexperiencecompany/gaia/commit/43503a5cdb05cd295369ea431b558e0957e0aede))
* Wrap Navbar and main content in LazyMotionProvider for improved animation handling ([9344494](https://github.com/theexperiencecompany/gaia/commit/93444949941b005e8fe40115582fe9929f0a2f71))

## [0.16.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.15.0...web-v0.16.0) (2026-02-23)


### Features

* Add a dedicated bots landing page and remove the unauthenticated bot mention API endpoint. ([6f901af](https://github.com/theexperiencecompany/gaia/commit/6f901affccfaaf63765952956cee627e7f95cec1))
* Add Bots, CLI, Added skills in codebase ([#487](https://github.com/theexperiencecompany/gaia/issues/487)) ([206675b](https://github.com/theexperiencecompany/gaia/commit/206675bf79e41da50e9f1870e854783a22dee785))
* Add Telegram bot, enhance platform linking with user profile data, and centralize bot command documentation. ([d8a3b55](https://github.com/theexperiencecompany/gaia/commit/d8a3b55da6c97403d196a193eb92b725ced656be))
* **bots:** Enhance Discord bot with rotating presence, DM welcome message, and context menu commands ([29ed4b7](https://github.com/theexperiencecompany/gaia/commit/29ed4b77a377e0be9fa7836da9295a188285635b))
* CLI (Command LIne Interface) to make it easy to self-host and contribute ([#431](https://github.com/theexperiencecompany/gaia/issues/431)) ([c6772df](https://github.com/theexperiencecompany/gaia/commit/c6772dfd60f1e60e7d559638ff133d40b3a65909))
* Enhance bot streaming stability and implementation, add Discord bot landing page, and update bot documentation. ([82024be](https://github.com/theexperiencecompany/gaia/commit/82024be147391761b2f6f88168d77d9e0739eb61))
* enhance CLI initialization flow with logging and Docker support; add Docker build workflow ([d6e2e05](https://github.com/theexperiencecompany/gaia/commit/d6e2e0572558a3203388ee832332f14a2ad6430b))
* Implement secure platform linking using link tokens and enhance WorkOS SSO with return URL handling. ([d0b1caf](https://github.com/theexperiencecompany/gaia/commit/d0b1caf7b72716d24ee740abdf2dca2eee1c7923))
* Improve docs structure and styling ([#489](https://github.com/theexperiencecompany/gaia/issues/489)) ([3a93bab](https://github.com/theexperiencecompany/gaia/commit/3a93bab27e25bd58401aedc3ab8a4f1d55f2974b))
* Improve docs structure and styling ([#489](https://github.com/theexperiencecompany/gaia/issues/489)) ([#490](https://github.com/theexperiencecompany/gaia/issues/490)) ([17c9475](https://github.com/theexperiencecompany/gaia/commit/17c94755e9f4b1160ff469eb166f5f042baa96da))
* Introducing GAIA bots ([#485](https://github.com/theexperiencecompany/gaia/issues/485)) ([c47c6b8](https://github.com/theexperiencecompany/gaia/commit/c47c6b839484181a0b465b87a11261ed4e83cc70))
* Multi channel notifications - Telegram, Discord ([#493](https://github.com/theexperiencecompany/gaia/issues/493)) ([27f601a](https://github.com/theexperiencecompany/gaia/commit/27f601a475bac044a9db6ca3add8b770dd239336))
* serialize Telegram message updates, improve Markdown parsing error handling, and refine streaming message break logic ([47390ec](https://github.com/theexperiencecompany/gaia/commit/47390ec2e7a277a2b7cf331f322636c2fac90842))
* **web:** add bot platform linking UI in settings ([403363f](https://github.com/theexperiencecompany/gaia/commit/403363fb5654c9268e3809a8453671fd8b24b016))


### Bug Fixes

* **bots:** Comprehensive audit — fix deployment, security, and functional bugs ([e83a7b7](https://github.com/theexperiencecompany/gaia/commit/e83a7b7b590c512827541567c94c4d12797aef8c))
* **mcp:** Raise ValueError for missing OAuth token in MCPClient ([b31263f](https://github.com/theexperiencecompany/gaia/commit/b31263f00e6bb42de89db835e6d0f582af20f1fa))
* minor cli improvements ([#495](https://github.com/theexperiencecompany/gaia/issues/495)) ([9d47723](https://github.com/theexperiencecompany/gaia/commit/9d47723e8fa87f3d5cbffc3f6b596021ce6a5648))
* update pre-commit config to exclude additional tsconfig.json files and improve code formatting in various scripts ([23e78ad](https://github.com/theexperiencecompany/gaia/commit/23e78ad0275ad623a723f7c4e79076bc651aa96f))

## [0.15.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.14.0...web-v0.15.0) (2026-02-16)


### Features

* add handling query parameter for deep linking ([#479](https://github.com/theexperiencecompany/gaia/issues/479)) ([1628a48](https://github.com/theexperiencecompany/gaia/commit/1628a48e78eb89eddaaf7d8c67e52af9c7915b75))
* Add unified PostHog analytics tracking across frontend and backend ([#456](https://github.com/theexperiencecompany/gaia/issues/456)) ([744902e](https://github.com/theexperiencecompany/gaia/commit/744902ed37a2096f0b3c5e0dad016a5af9868c6d))
* automatic creation of workflows ([#459](https://github.com/theexperiencecompany/gaia/issues/459)) ([f8391a2](https://github.com/theexperiencecompany/gaia/commit/f8391a2f983063b7059b79bcb169b2717b1e8e19))
* Comprehensive Posthog setup, fix: MCP related issues ([#458](https://github.com/theexperiencecompany/gaia/issues/458)) ([2e25e0b](https://github.com/theexperiencecompany/gaia/commit/2e25e0b9defac009d74c938e11f0f31bee0c2bae))
* **landing:** Add interactive demo sections with chat and workflow showcases ([#472](https://github.com/theexperiencecompany/gaia/issues/472)) ([2218aa4](https://github.com/theexperiencecompany/gaia/commit/2218aa48816cae4e6ed5b9e8c0f79b116588af75))
* **pricing:** Update pricing plans to reflect new $30/month tier and adjust limits ([#469](https://github.com/theexperiencecompany/gaia/issues/469)) ([25e7f25](https://github.com/theexperiencecompany/gaia/commit/25e7f252f69684138851efab7fefe2aad7bebcea))
* **seo:** Add FAQ data and SEO enhancements for better discoverability ([#471](https://github.com/theexperiencecompany/gaia/issues/471)) ([7b23c67](https://github.com/theexperiencecompany/gaia/commit/7b23c6712dcf3b268ea7a6a8759525e646f2cfce))
* Update Tool calling works blog & manifesto, and minor landing p… ([#477](https://github.com/theexperiencecompany/gaia/issues/477)) ([10ddc7b](https://github.com/theexperiencecompany/gaia/commit/10ddc7be52907bb2810114234418787aad257bd8))
* Update Tool calling works blog & manifesto, and minor landing page improvements ([#476](https://github.com/theexperiencecompany/gaia/issues/476)) ([fc98e21](https://github.com/theexperiencecompany/gaia/commit/fc98e21e1362361051844b76daad82958c7cd061))
* **workflows:** Add execution history tracking and UI ([#461](https://github.com/theexperiencecompany/gaia/issues/461)) ([c351046](https://github.com/theexperiencecompany/gaia/commit/c3510469cbce74cf031e08a138dae23cf6d62035))
* **workflows:** improve MCP orchestration and improve tooling, indexing, execution history ([#462](https://github.com/theexperiencecompany/gaia/issues/462)) ([7f79f14](https://github.com/theexperiencecompany/gaia/commit/7f79f14304cf1530a761bfcd375a75d121eddd65))


### Bug Fixes

* Bug fixes related to integration names, sidebar, MCP ([#478](https://github.com/theexperiencecompany/gaia/issues/478)) ([4124592](https://github.com/theexperiencecompany/gaia/commit/412459236c9ea12eca5edb909f618c16f20acfd7))
* Normalize MCP Namespaces, Improve Tool Indexing, and Add Integration Cleanup, and minor fixes ([#460](https://github.com/theexperiencecompany/gaia/issues/460)) ([f47389c](https://github.com/theexperiencecompany/gaia/commit/f47389caf675d5e873ccf6284969dece0b3c3b17))
* Posthog MCP not being connected, schema breaking. Updated twitter toolkit, and other mcp fixes ([#457](https://github.com/theexperiencecompany/gaia/issues/457)) ([8772df6](https://github.com/theexperiencecompany/gaia/commit/8772df6c54dfbeb49ed2df7b6d0b3726bebb199b))
* update user reference ([aee11f4](https://github.com/theexperiencecompany/gaia/commit/aee11f4fbcfad5d435dbda1b6f07d7885d74bd74))
* update user reference ([#454](https://github.com/theexperiencecompany/gaia/issues/454)) ([4b84855](https://github.com/theexperiencecompany/gaia/commit/4b84855467f7e8d6d2e8e42b2164d4b597484551))

## [0.14.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.13.0...web-v0.14.0) (2026-01-30)

### Features

- enhance background task management and fix bot configuration keys to be optional ([#441](https://github.com/theexperiencecompany/gaia/issues/441)) ([5de0c96](https://github.com/theexperiencecompany/gaia/commit/5de0c960740d813e45e46ef3c8074d40ce1fd6d6))
- enhance background task management and improve message persistence handling ([16a28f2](https://github.com/theexperiencecompany/gaia/commit/16a28f22ad9c441817a1fef8c6a535781bc654aa))

### Bug Fixes

- Minor patches (30th Jan) ([#448](https://github.com/theexperiencecompany/gaia/issues/448)) ([45f060a](https://github.com/theexperiencecompany/gaia/commit/45f060a660d580ec41d268e91f6f89d0f9d24664))
- Minor patches 30 jan ([#447](https://github.com/theexperiencecompany/gaia/issues/447)) ([5a732d6](https://github.com/theexperiencecompany/gaia/commit/5a732d66ac374fe5602f77dccb7f9126ed74b659))

## [0.13.0](https://github.com/theexperiencecompany/gaia/compare/web-v0.12.0...web-v0.13.0) (2026-01-28)

### Features

- add chat description in sidebar when new conversation initiated in voice mode ([e4e3849](https://github.com/theexperiencecompany/gaia/commit/e4e384938af57b5e05d4e4235049d0c555f05423))
- add NotificationProvider and UI updates ([#422](https://github.com/theexperiencecompany/gaia/issues/422)) ([8608485](https://github.com/theexperiencecompany/gaia/commit/8608485f6e4e3372af6919b1c22cd5cb38804642))
- Add WaveSpinnerSquare component and wave animation styles ([9768068](https://github.com/theexperiencecompany/gaia/commit/9768068ea700f2044bdc2ec8affac8c4c0750113))
- **notifications:** implement real-time notifications via WebSocket and add related hooks ([2756256](https://github.com/theexperiencecompany/gaia/commit/27562566d6ed826161decaadd5d146968106f76c))
- prompt optimization for memory ([#436](https://github.com/theexperiencecompany/gaia/issues/436)) ([cfb7dc1](https://github.com/theexperiencecompany/gaia/commit/cfb7dc1399c132ceee3ddb55a2b2a940b1851422))
- prompt optimization for memory ([#436](https://github.com/theexperiencecompany/gaia/issues/436)) ([#440](https://github.com/theexperiencecompany/gaia/issues/440)) ([b33125d](https://github.com/theexperiencecompany/gaia/commit/b33125d3d60402d019d10173d51b8861848cf76a))
- Public Integrations and MCP with Marketplace page ([#430](https://github.com/theexperiencecompany/gaia/issues/430)) ([1ba6055](https://github.com/theexperiencecompany/gaia/commit/1ba6055f8d81c223d33ffc89d0ece1a6d28fa74b))
- push notification for mobile app ([#421](https://github.com/theexperiencecompany/gaia/issues/421)) ([a00820f](https://github.com/theexperiencecompany/gaia/commit/a00820feafa8288488384d1f9ffdcfcaf4431cb7))
- Retry message and minor landing page improvements ([#427](https://github.com/theexperiencecompany/gaia/issues/427)) ([eb17c6c](https://github.com/theexperiencecompany/gaia/commit/eb17c6ccdd6c55f54622e5e192641bdc153b7934))

### Bug Fixes

- prevent duplicate voice msg by manual sync on endCall ([8f5a9b8](https://github.com/theexperiencecompany/gaia/commit/8f5a9b88dc2452e10fff0be3ffde4467b5e7545d))
- sensitive bar visualizer bug fixed ([9af70b2](https://github.com/theexperiencecompany/gaia/commit/9af70b2333f53be1b767360b34a6461bc4a1eccb))
- streaming issues and minor bugs ([#429](https://github.com/theexperiencecompany/gaia/issues/429)) ([98bb4d7](https://github.com/theexperiencecompany/gaia/commit/98bb4d7ea1ca4f4827093b3062d638a240d689f7))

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

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/web-v0.11.0...web-v0.12.0

## [0.11.0](https://github.com/theexperiencecompany/gaia/compare/v0.10.1...v0.11.0) (2025-12-19)

### release

- v0.11.0 - New Monorepo setup using NX, Beta Desktop & Mobile app setup, Voice Mode etc ([#378](https://github.com/theexperiencecompany/gaia/issues/378)) ([8e72443](https://github.com/theexperiencecompany/gaia/commit/8e72443a1f56edf8e864cd0258ba26f03c81ddc1))

### Features

- **mobile:** Setup NativeWindCSS and reusable components ([#380](https://github.com/theexperiencecompany/gaia/issues/380)) ([80d995e](https://github.com/theexperiencecompany/gaia/commit/80d995ef423773e31530fa8fe6178a39db1fde78))
- Setup a monorepo with apps/ directory structure using NX ([#369](https://github.com/theexperiencecompany/gaia/issues/369)) ([230ecb9](https://github.com/theexperiencecompany/gaia/commit/230ecb9611b4fbc16b676010aa831c1a38d0f71e))

### Bug Fixes

- standardize quotes in pnpm-workspace.yaml for consistency and formatting ([fd10238](https://github.com/theexperiencecompany/gaia/commit/fd102387491d1747b55968d1648a0ae1a15f3dd9))

### Miscellaneous Chores

- release 0.5.1 ([a011469](https://github.com/theexperiencecompany/gaia/commit/a011469403974c3e0dc3e19fb39a6c6e8e6e9647))

## 0.10.1 (2025-11-22)

## What's Changed

- fix: Allow sending messages with file uploads and improve tool hashing + batch processing by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/346

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.10.0...v0.10.1

## 0.10.0 (2025-11-22)

## What's Changed

- fix: Remove dummy data from explore workflows, workflows ui improvements & minor bug fixes by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/328
- fix: gemini empty ai response by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/330
- feat: enhance ComparisonTable with integration props and improve layout by @SahilSoni27 in https://github.com/theexperiencecompany/gaia/pull/332
- release: v0.9.1 by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/333
- fix: checkpointer posgresql issue by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/335
- chore: release master by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/334
- refactor(ui): Updated pricing bento cards with new labels and feature sets by @darsh145 in https://github.com/theexperiencecompany/gaia/pull/329
- fix: pricing page issues and payment issues by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/337
- fix: integrate Mem0 v2 API and overhaul memory service & onboarding fixes by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/339
- fix: memory issues related to mem0 by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/340
- feat: enhance subscription settings UI and add new subscription illustration by @darsh145 in https://github.com/theexperiencecompany/gaia/pull/342
- fix: fixed weird message behaviour with indexdb by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/341
- chore: added integration tools and enhanced security for redirect by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/343
- release: security fixes and dexie fixes by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/344

## New Contributors

- @SahilSoni27 made their first contribution in https://github.com/theexperiencecompany/gaia/pull/332
- @darsh145 made their first contribution in https://github.com/theexperiencecompany/gaia/pull/329

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.9.0...v0.10.0

## 0.9.0 (2025-11-18)

## What's Changed

- fix: update integration identifiers for Google services to use lowerc… by @Dhruv-Maradiya in https://github.com/theexperiencecompany/gaia/pull/317
- fix: Bug fixes and production stability improvements by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/321
- fix: Reddit tool improvements by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/322
- release: v0.8.2 by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/325
- chore: release master by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/326

**Full Changelog**: https://github.com/theexperiencecompany/gaia/compare/v0.8.1...v0.9.0

## 0.8.1 (2025-11-17)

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
- ci(workflows): stop containers before pulling and remove --no-deps in deploy job by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/315
- chore: release master by @aryanranderiya in https://github.com/theexperiencecompany/gaia/pull/301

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

- A better global keyboard command menu ([#258](https://github.com/theexperiencecompany/gaia/issues/258)) ([17bb930](https://github.com/theexperiencecompany/gaia/commit/17bb93076986b4676a9b70b111ddabdc8850a2d3))
- add menu accordion state management to UI store ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- add menu accordion state management to UI store ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- Better Web Search & Webpage Fetch ([#256](https://github.com/theexperiencecompany/gaia/issues/256)) ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- **chat:** Implement Dexie.js Caching ([#240](https://github.com/theexperiencecompany/gaia/issues/240)) ([3b2f30e](https://github.com/theexperiencecompany/gaia/commit/3b2f30e4c09f71a6ae81177966e984cd4c4ef7c6))
- enhance SidebarTopButtons with accordion for menu items ([185861b](https://github.com/theexperiencecompany/gaia/commit/185861bf2ad7a8753d8af45efe9fc7ac967f806d))
- enhance SidebarTopButtons with accordion for menu items ([2e72e6b](https://github.com/theexperiencecompany/gaia/commit/2e72e6b3cf4d68219a7d6ed21d5d83f13bd6d1ef))
- Improve blogs to use Markdown file-based approach ([#269](https://github.com/theexperiencecompany/gaia/issues/269)) ([331cc07](https://github.com/theexperiencecompany/gaia/commit/331cc074f923d9fc1ac1342149a31ac7e6fa3086))
- Minor Landing page improvements + Contact page ([#244](https://github.com/theexperiencecompany/gaia/issues/244)) ([e397158](https://github.com/theexperiencecompany/gaia/commit/e397158cc8e6caf9429fb52b166cca49bdb99a17))
- Minor onboarding & memory improvements ([#251](https://github.com/theexperiencecompany/gaia/issues/251)) ([9c3da0e](https://github.com/theexperiencecompany/gaia/commit/9c3da0e7bc38df99f8d6cef4e060ded169510682))
- More ai calendar stuff ([#275](https://github.com/theexperiencecompany/gaia/issues/275)) ([46cfc1b](https://github.com/theexperiencecompany/gaia/commit/46cfc1b98d26090cdb2e19dc3de0441157663e6e))
- Natural language processing in todo add modal like todoist + minor changes ([#257](https://github.com/theexperiencecompany/gaia/issues/257)) ([07df8f5](https://github.com/theexperiencecompany/gaia/commit/07df8f566c14958fb466f9349a4293eefc5fa047))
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
