#!/bin/sh
set -e

# Replace ${DJANGO_UPSTREAM} in nginx config with actual value
UPSTREAM="${DJANGO_UPSTREAM:-http://django:8008}"
sed -i 's|\${DJANGO_UPSTREAM}|'"${UPSTREAM}"'|g' /etc/nginx/conf.d/default.conf

# Runtime switches (V158): one image serves every deployment, so these cannot be
# build-time NUXT_PUBLIC_* — they are read from /env.json by the SPA at load.
# Unset means false; the SPA treats a missing file as false too.
MULTI="${MULTI_BACKEND:-false}"
PROBE="${AUTO_SERVER_PROBE:-false}"
cat > /usr/share/nginx/html/env.json <<EOF
{"multi_backend": $MULTI, "auto_probe": $PROBE}
EOF

exec nginx -g 'daemon off;'
