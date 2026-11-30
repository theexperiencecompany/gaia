# Effect UI server render proof

`ssr-proof.mjs` proves `/todos?effect=1` is rendered by `HtmlServer.renderToHtml`
in the Next server and hydrated by `HtmlHydrate` in the browser. It mints a
throwaway dev user, seeds one todo, and checks the response and the hydrated
page:

- the response HTML contains the todo row and no `Loading tasks` fallback,
- the row belongs to the request's `dev_bypass_user` cookie,
- the client makes no second `/todos?completed=false` request,
- React logs no hydration warning, the row set is not duplicated, and a
  checkbox click still sends its `PUT`.

Run it from `apps/web` with the dev stack up (web 3740, API 8740):

```bash
node scripts/effect-ui/ssr-proof.mjs
```

Ports and the user are overridable:

```bash
WEB_PORT=3740 API_PORT=8740 SSR_PROOF_USER=ssr-proof@gaia.local \
  node scripts/effect-ui/ssr-proof.mjs
```

Manual check. The row appears after the route shell because Next streams the
`(main)` layout before the page's data resolves; the offset is printed by the
script (about 218 KB of 226 KB on the dev stack).

```bash
curl -s http://localhost:3740/todos?effect=1 \
  -H 'cookie: dev_bypass_user=effect-ui@gaia.local' \
  | grep -c 'data-row-id='
curl -s http://localhost:3740/todos?effect=1 \
  -H 'cookie: dev_bypass_user=effect-ui@gaia.local' \
  | grep -c 'Loading tasks'
```

The first count is the todo rows, the second is `0`. The React route
(`/todos` without `?effect=1`) has no `data-row-id` in its response.

Tuning. `EFFECT_UI_SSR_BUDGET_MS` (default `2000`) caps how long the server
waits for the page's queries. A miss renders the page's loading view and the
client fetches once after hydration; it never fails the request.

Type and build checks:

```bash
cd apps/web
node ../../scripts/ts/type-check.mjs --noEmit
NEXT_PUBLIC_API_BASE_URL=http://localhost:8740/api/v1/ npx nx next:build
```
