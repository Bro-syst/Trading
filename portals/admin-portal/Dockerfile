# syntax=docker/dockerfile:1.7

FROM node:22.17.0-alpine3.22@sha256:fc3e945f920b7e3000cd1af86c4ae406ec70c72f328b667baf0f3a8910d69eed AS build

ARG VITE_API_BASE_URL=
ARG VITE_API_TIMEOUT_MS=5000
ARG VITE_APP_VERSION=web-1.0.0
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_API_TIMEOUT_MS=${VITE_API_TIMEOUT_MS} \
    VITE_APP_VERSION=${VITE_APP_VERSION}

WORKDIR /workspace/admin-portal
COPY admin-portal/package.json admin-portal/package-lock.json ./
RUN npm ci --ignore-scripts
COPY tsconfig.base.json /workspace/tsconfig.base.json
COPY admin-portal/index.html admin-portal/postcss.config.cjs admin-portal/tailwind.config.cjs admin-portal/tsconfig.json admin-portal/vite.config.ts ./
COPY admin-portal/src ./src
COPY admin-portal/public ./public
RUN npm run build

FROM nginx:1.28.0-alpine@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284 AS runtime

ARG VITE_APP_VERSION=web-1.0.0
LABEL org.opencontainers.image.title="OTC Desk Admin Portal" \
      org.opencontainers.image.version="${VITE_APP_VERSION}"

COPY deployment/nginx/nginx.conf /etc/nginx/nginx.conf
COPY --from=build --chown=101:101 /workspace/admin-portal/dist /usr/share/nginx/html

USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/health"]

ENTRYPOINT []
CMD ["nginx", "-g", "daemon off;"]
