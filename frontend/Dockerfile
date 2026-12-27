# syntax=docker/dockerfile:1.7
#
# SCOPE frontend image: static Vite/React build served by unprivileged nginx.
#   docker build -t scope-frontend:dev frontend/
#
# Contains only the compiled static assets + nginx config. No data, no secrets.
# The browser talks to /api/... on the same origin; nginx proxies that to the
# `api` service (prefix stripped), so no backend URL is compiled into the bundle.

ARG NODE_IMAGE=node:22.23.3-alpine
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.28.2-alpine

# ---------------------------------------------------------------------------
# Stage 1: build
# ---------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS build
WORKDIR /src
ENV CI=true NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false NPM_CONFIG_UPDATE_NOTIFIER=false

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2: serve
# ---------------------------------------------------------------------------
FROM ${NGINX_IMAGE} AS runtime

ARG VERSION=dev
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="scope-frontend" \
      org.opencontainers.image.description="SCOPE web UI (static build + nginx reverse proxy, no data)" \
      org.opencontainers.image.source="https://github.com/mtiessler/scope-kg" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}"

# Replace the default server block; the base image already runs as uid 101.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
