#!/usr/bin/env bash
# Proves gaia-entrypoint.sh: a data directory created on alpine (musl) has invalid text btrees
# under this image's official entrypoint, and none after this image's own first start, which
# records the glibc collation version so the next start rebuilds nothing.
#
#   bash infra/docker/postgres/test-musl-adoption.sh
set -euo pipefail

MUSL_IMAGE="postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71"
RUN_ID="gaia-pg-musl-adoption-$$"
IMAGE="$RUN_ID:test"
VOLUME="$RUN_ID"
DB="langgraph"
REBUILD_LOG='was created on musl; rebuilding its btree indexes for glibc'

cleanup() {
	docker rm -f "$RUN_ID" >/dev/null 2>&1 || true
	docker volume rm "$VOLUME" >/dev/null 2>&1 || true
	docker image rm "$IMAGE" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
	printf 'FAIL: %s\n' "$1" >&2
	docker logs "$RUN_ID" 2>&1 | tail -n 30 >&2 || true
	exit 1
}

# start <image> [entrypoint]: run a server on the volume and wait until it serves TCP.
start() {
	local image="$1" entrypoint=()
	[ -z "${2:-}" ] || entrypoint=(--entrypoint "$2")
	docker rm -f "$RUN_ID" >/dev/null 2>&1 || true
	docker run -d --name "$RUN_ID" --network none -e POSTGRES_PASSWORD=test -e POSTGRES_DB="$DB" \
		-v "$VOLUME:/var/lib/postgresql" ${entrypoint[@]+"${entrypoint[@]}"} "$image" postgres >/dev/null
	for _ in $(seq 120); do
		if docker exec "$RUN_ID" pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null; then
			return 0
		fi
		sleep 0.5
	done
	fail "$image did not start"
}

stop() {
	docker stop -t 30 "$RUN_ID" >/dev/null
}

sql() {
	docker exec -i "$RUN_ID" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -qAt
}

# invalid_btrees <db>: how many btree indexes amcheck finds out of order.
invalid_btrees() {
	sql "$1" <<-'EOSQL'
		SET client_min_messages = warning;
		CREATE EXTENSION IF NOT EXISTS amcheck;
		CREATE OR REPLACE FUNCTION pg_temp.invalid_btrees() RETURNS int LANGUAGE plpgsql AS $$
		DECLARE ix oid; bad int := 0;
		BEGIN
			FOR ix IN SELECT i.indexrelid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
				JOIN pg_am a ON a.oid = c.relam WHERE a.amname = 'btree' AND i.indisvalid AND c.relpersistence <> 't'
			LOOP
				BEGIN PERFORM bt_index_check(ix, true); EXCEPTION WHEN OTHERS THEN bad := bad + 1; END;
			END LOOP;
			RETURN bad;
		END $$;
		SELECT pg_temp.invalid_btrees();
	EOSQL
}

docker build -q -t "$IMAGE" "$(dirname "$0")" >/dev/null
docker volume create "$VOLUME" >/dev/null

start "$MUSL_IMAGE"
# Mixed case sorts uppercase-first by code point (musl) and case-blind under glibc.
sql "$DB" <<-'EOSQL'
	CREATE TABLE names (name text PRIMARY KEY);
	INSERT INTO names SELECT CASE WHEN i % 2 = 0 THEN upper(md5(i::text)) ELSE md5(i::text) END || '-' || i
	FROM generate_series(1, 5000) AS i;
EOSQL
[ "$(invalid_btrees "$DB")" = 0 ] || fail "the musl image reports invalid indexes on its own data"
stop

start "$IMAGE" docker-entrypoint.sh
[ "$(invalid_btrees "$DB")" -gt 0 ] || fail "the musl data looks valid under glibc, so this test proves nothing"
stop

start "$IMAGE"
[[ "$(docker logs "$RUN_ID" 2>&1)" == *"\"$DB\" $REBUILD_LOG"* ]] || fail "no rebuild was logged for $DB"
for db in "$DB" postgres; do
	[ "$(invalid_btrees "$db")" = 0 ] || fail "$db still has invalid btree indexes"
done
[ "$(sql postgres <<<"SELECT count(*) FROM pg_database WHERE datcollversion IS NULL")" = 0 ] ||
	fail "a database has no recorded collation version"
[ "$(sql "$DB" <<<"SELECT count(*) FROM names")" = 5000 ] || fail "rows were lost"
stop

start "$IMAGE"
[[ "$(docker logs "$RUN_ID" 2>&1)" != *"$REBUILD_LOG"* ]] || fail "the second start rebuilt indexes again"
stop

printf 'ok: a musl data directory is rebuilt once and serves valid indexes\n'
