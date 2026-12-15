FROM node:22-alpine AS builder
WORKDIR /app/client

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .

ARG NEXT_PUBLIC_API_BASE_URL
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_TELEMETRY_DISABLED=1

RUN node ./node_modules/next/dist/bin/next build

FROM node:22-alpine AS runner
WORKDIR /app/client

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=8080

COPY --from=builder /app/client/package.json ./package.json
COPY --from=builder /app/client/node_modules ./node_modules
COPY --from=builder /app/client/.next ./.next

EXPOSE 8080

CMD ["sh", "-c", "node ./node_modules/next/dist/bin/next start -p ${PORT:-8080} -H 0.0.0.0"]