#!/bin/sh
# Starts both interfaces from one container:
#   website    → :3000 (static, served from the bind-mounted source)
#   backoffice → :3001 (inventory TypeScript recompiled on change + static server with API proxy)
set -e
cd /repo/uis/backoffice/inventory
npm run build                                  # first build (TS → dist + NexovaAuth bundle)
# Polling: bind mounts on Docker VMs (macOS) do not always deliver file-change events.
npx tsc -p tsconfig.json --watch --preserveWatchOutput --watchFile dynamicPriorityPolling --watchDirectory dynamicPriorityPolling &
HOST=0.0.0.0 PORT=3001 node serve.cjs &
cd /repo/uis/website
HOST=0.0.0.0 PORT=3000 npm run dev &
# Stop the container if any process exits.
wait -n 2>/dev/null || wait
