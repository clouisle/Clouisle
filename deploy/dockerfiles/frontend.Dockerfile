# ---- Builder ----
FROM oven/bun:1-debian AS builder

WORKDIR /app
COPY frontend/package.json frontend/bun.lock* ./
RUN bun install

COPY frontend/ ./

ENV NODE_ENV=production

ARG VITE_APP_VERSION=0.0.0-dev
ARG VITE_BUILD_DATE=unknown
ENV VITE_APP_VERSION=${VITE_APP_VERSION}
ENV VITE_BUILD_DATE=${VITE_BUILD_DATE}

RUN bun run build

# ---- Runtime ----
FROM nginx:1.27.5-alpine

# Runtime-configurable upstream origin (no path), rendered into
# /etc/nginx/conf.d/default.conf by the official image entrypoint. No rebuild
# is needed to point at a differently named API service.
ARG BACKEND_INTERNAL_URL=http://api:8000
ENV BACKEND_INTERNAL_URL=${BACKEND_INTERNAL_URL}

# Makes the official entrypoint export /etc/resolv.conf nameservers as
# NGINX_LOCAL_RESOLVERS, used by the resolver directive in the template.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1

COPY deploy/nginx/default.conf /etc/nginx/templates/default.conf.template
COPY deploy/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY deploy/nginx/api-proxy.conf /etc/nginx/snippets/api-proxy.conf
COPY deploy/nginx/docker-entrypoint.sh /usr/local/bin/clouisle-entrypoint

RUN chmod +x /usr/local/bin/clouisle-entrypoint

COPY --from=builder /app/dist /usr/share/nginx/html

RUN rm -f /etc/nginx/conf.d/default.conf

EXPOSE 3000

ENTRYPOINT ["/usr/local/bin/clouisle-entrypoint"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:3000/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
