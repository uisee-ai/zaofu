#!/bin/bash
# Some agent-browser builds add sandbox opt-outs inside containers.
set -eu
args=()
for arg do
    case "$arg" in
        --no-sandbox|--disable-setuid-sandbox) ;;
        *) args+=("$arg") ;;
    esac
done
exec "$ZF_CHROME" "${args[@]}"
