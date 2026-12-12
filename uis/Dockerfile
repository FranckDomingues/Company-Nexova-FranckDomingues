# Nexova interfaces — one development container, two apps:
#   website (public site) on 3000 · backoffice (internal tools) on 3001
# Build context: /uis. Compose bind-mounts ./uis so host edits are served without rebuilding.
FROM node:22-alpine

WORKDIR /repo/uis

# Dependencies of each app are installed separately (their lockfiles change independently).
COPY website/package.json website/package-lock.json ./website/
RUN cd website && npm ci --no-audit --no-fund

COPY backoffice/inventory/package.json backoffice/inventory/package-lock.json ./backoffice/inventory/
RUN cd backoffice/inventory && npm ci --no-audit --no-fund

COPY backoffice/suppliers/package.json backoffice/suppliers/package-lock.json ./backoffice/suppliers/
RUN cd backoffice/suppliers && npm ci --no-audit --no-fund

COPY . .
RUN chmod +x start.sh

EXPOSE 3000 3001
CMD ["./start.sh"]
