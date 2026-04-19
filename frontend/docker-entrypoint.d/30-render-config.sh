#!/bin/sh
set -eu

envsubst '${FRONTEND_API_BASE_URL} ${FRONTEND_WS_BASE_URL} ${FRONTEND_AUTH_BASE_URL}' \
  < /usr/share/nginx/html/config.js.template \
  > /usr/share/nginx/html/config.js
