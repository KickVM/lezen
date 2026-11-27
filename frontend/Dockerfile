# syntax=docker/dockerfile:1
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

FROM node:22-alpine AS build
WORKDIR /app
ARG BACKEND_INTERNAL_URL=http://127.0.0.1:8000
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
RUN addgroup -S lezen && adduser -S lezen -G lezen
COPY --from=build --chown=lezen:lezen /app/.next/standalone ./
COPY --from=build --chown=lezen:lezen /app/.next/static ./.next/static
COPY --from=build --chown=lezen:lezen /app/public ./public
USER lezen
EXPOSE 3000
CMD ["sh", "-c", "PORT=${PORT:-3000} node server.js"]
