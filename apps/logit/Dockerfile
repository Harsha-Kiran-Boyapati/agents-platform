# Build context is ./apps (see docker-compose.yml), so the shared voice module comes along.
FROM node:20-alpine
WORKDIR /app/logit
COPY logit/package.json logit/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY voice /app/voice
COPY logit/server.js logit/store.js logit/ai.js ./
COPY logit/public ./public
ENV PORT=3000
EXPOSE 3000
USER node
CMD ["node", "server.js"]
