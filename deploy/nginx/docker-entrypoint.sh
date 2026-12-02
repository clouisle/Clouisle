#!/bin/sh
set -eu

# Normalize the runtime API origin before the official nginx entrypoint
# renders the config template:
#   * default to the in-cluster service name
#   * strip trailing slashes
#   * reject non-origin values (a URI path would replace /api/... in proxy_pass)
backend="${BACKEND_INTERNAL_URL:-http://api:8000}"
while [ "${backend%/}" != "$backend" ]; do
    backend="${backend%/}"
done

case "$backend" in
    http://?*|https://?*) ;;
    *)
        echo "BACKEND_INTERNAL_URL must be an absolute http(s) origin" >&2
        exit 1
        ;;
esac

authority="${backend#*://}"
case "$authority" in
    ""|*[/?#]*)
        echo "BACKEND_INTERNAL_URL must not contain a path, query, or fragment" >&2
        exit 1
        ;;
esac

export BACKEND_INTERNAL_URL="$backend"
exec /docker-entrypoint.sh "$@"
