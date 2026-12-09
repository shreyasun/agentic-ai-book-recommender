FROM node:22-alpine AS deps
WORKDIR /app/client

COPY client/package.json client/package-lock.json ./
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /app/client

COPY --from=deps /app/client/node_modules ./node_modules
COPY client ./

ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app/client

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000

COPY --from=builder /app/client/package.json ./package.json
COPY --from=builder /app/client/node_modules ./node_modules
COPY --from=builder /app/client/.next ./.next

EXPOSE 3000

CMD ["npm", "run", "start"]