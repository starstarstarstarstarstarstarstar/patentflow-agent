# syntax=docker/dockerfile:1
# The front end: built with pnpm, then served by Caddy, which also passes /v1/* and /health
# on to the service. So the browser talks to ONE address, the same arrangement as the
# development server (cloud/web/vite.config.ts), and the refresh cookie needs no
# cross-site setting.
#
#   docker build -f deploy/web.Dockerfile -t prooflayer-web:local .

# ---------------------------------------------------------------- build (thrown away)
FROM node:22-alpine AS build
WORKDIR /web
# The version package.json names in "packageManager".
RUN npm install --global pnpm@11.1.2
COPY cloud/web/package.json cloud/web/pnpm-lock.yaml cloud/web/pnpm-workspace.yaml ./
# --frozen-lockfile: install exactly what the lock file says, or fail.
RUN pnpm install --frozen-lockfile
COPY cloud/web ./
# check:bundle searches the built files for anything that looks like a secret.
RUN pnpm run build && pnpm run check:bundle

# ---------------------------------------------------------------- web
FROM caddy:2-alpine AS web
# Where Caddy keeps the TLS certificates it obtains (production only). Moved to a folder
# this image's user owns; the stock image keeps them under /data, owned by root.
ENV XDG_DATA_HOME=/var/lib/caddy/data XDG_CONFIG_HOME=/var/lib/caddy/config
RUN mkdir -p /var/lib/caddy/data /var/lib/caddy/config && chown -R 10002:10002 /var/lib/caddy
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /web/dist /srv
# Not root. The ports inside the container are 8080 and 8443 (see the Caddyfile), which a
# plain user may open; Docker maps the outside ports onto them.
USER 10002:10002
EXPOSE 8080 8443
# A listener of its own on 8081 that only says "ok": the main one may redirect to HTTPS.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=5 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/healthz"]
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
