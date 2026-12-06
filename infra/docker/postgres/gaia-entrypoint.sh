#!/usr/bin/env bash
# The official entrypoint, after rebuilding the text indexes of a data directory made on alpine.
# musl sorts text by code point and glibc linguistically, so a btree built under musl is out of
# order here. musl records no collation version: a database whose datcollversion is NULL but
# glibc reports one was created on musl. Its btrees are rebuilt and the version recorded before
# Postgres serves, so this runs once per data directory.
set -Eeo pipefail

# shellcheck source=/dev/null
source /usr/local/bin/docker-entrypoint.sh

# adopt_sql <database> [psql args...]: run SQL from stdin on the private-socket server.
adopt_sql() {
	local database="$1"
	shift
	POSTGRES_DB= docker_process_sql --host "$ADOPT_SOCKET_DIR" --dbname "$database" "$@"
}

adopt_musl_databases() {
	local databases database
	databases="$(adopt_sql postgres --tuples-only --no-align <<-'EOSQL'
		SELECT datname FROM pg_database
		WHERE datlocprovider = 'c' AND datcollversion IS NULL
		  AND pg_database_collation_actual_version(oid) IS NOT NULL
		ORDER BY datname;
	EOSQL
	)"
	[ -n "$databases" ] || return 0

	while IFS= read -r database; do
		printf 'gaia-postgres: database "%s" was created on musl; rebuilding its btree indexes for glibc\n' "$database"
		if [ "$(adopt_sql postgres --tuples-only --no-align --set db="$database" \
			<<<"SELECT datallowconn FROM pg_database WHERE datname = :'db';")" = t ]; then
			adopt_sql "$database" <<-'EOSQL'
				DO $$
				DECLARE ix regclass;
				BEGIN
					FOR ix IN
						SELECT c.oid::regclass FROM pg_index i
						JOIN pg_class c ON c.oid = i.indexrelid
						JOIN pg_am a ON a.oid = c.relam
						WHERE a.amname = 'btree' AND c.relpersistence <> 't'
						  AND c.relnamespace NOT IN ('pg_catalog'::regnamespace, 'pg_toast'::regnamespace, 'information_schema'::regnamespace)
					LOOP
						EXECUTE format('REINDEX INDEX %s', ix);
					END LOOP;
				END $$;
			EOSQL
		fi
		adopt_sql postgres --set db="$database" \
			<<<"UPDATE pg_database SET datcollversion = pg_database_collation_actual_version(oid) WHERE datname = :'db';"
	done <<<"$databases"
}

if [ "${1:0:1}" = '-' ]; then
	set -- postgres "$@"
fi

if [ "$1" = 'postgres' ] && ! _pg_want_help "$@"; then
	docker_setup_env
	docker_create_db_directories
	if [ "$(id -u)" = '0' ]; then
		exec gosu postgres "$BASH_SOURCE" "$@"
	fi
	if [ -n "$DATABASE_ALREADY_EXISTS" ]; then
		export PGPASSWORD="${PGPASSWORD:-$POSTGRES_PASSWORD}"
		# A private socket: a pg_isready healthcheck must not pass while indexes are rebuilt.
		ADOPT_SOCKET_DIR="$(mktemp -d)"
		docker_temp_server_start "$@" -c unix_socket_directories="$ADOPT_SOCKET_DIR"
		adopt_musl_databases
		docker_temp_server_stop
		rm -rf "$ADOPT_SOCKET_DIR"
		unset PGPASSWORD
	fi
fi

exec docker-entrypoint.sh "$@"
