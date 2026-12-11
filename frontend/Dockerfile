# Stage 1 — build static SPA bundle
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

# NUXT_PUBLIC_* is inlined at `nuxt generate` time. Declared without defaults so an
# unset build arg leaves the variable *absent* and `frontend/.env` /
# `nuxt.config.ts` defaults win — an ARG default would enter the build env as an
# empty string and blank the maps key.
ARG NUXT_PUBLIC_GOOGLE_MAPS_API_KEY
ARG NUXT_PUBLIC_MAP_CENTER
ARG NUXT_PUBLIC_MAP_ZOOM
ARG NUXT_PUBLIC_MAP_REFRESH_INTERVAL
ARG NUXT_PUBLIC_MEMBERS_REFRESH_INTERVAL

COPY . .
RUN npm run generate

# Stage 2 — serve static + proxy auth/API to Django
FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/.output/public /usr/share/nginx/html
COPY entrypoint-frontend.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh
ENV DJANGO_UPSTREAM=http://django:8008
EXPOSE 80
ENTRYPOINT ["/docker-entrypoint.sh"]
