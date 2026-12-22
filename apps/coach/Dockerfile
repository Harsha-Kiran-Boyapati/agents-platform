# Build context is ./apps (see docker-compose.yml), so the shared voice module comes along.
FROM node:20-alpine
WORKDIR /app/coach
COPY coach/package.json coach/package-lock.json ./
RUN npm install --omit=dev --no-audit --no-fund
COPY voice /app/voice
COPY coach/server.js coach/mock-coach.js coach/platform-coach.js coach/memory.js coach/system_prompt.md ./
COPY coach/public ./public
ENV PORT=3000 COACH_DATA_DIR=/data
RUN mkdir -p /data && chown node:node /data
VOLUME /data
EXPOSE 3000
USER node
CMD ["node", "server.js"]
