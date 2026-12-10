#!/usr/bin/env bash
# Stop a background `studio serve` started with nohup / start.sh in another terminal.
pkill -f "studio serve" && echo "studio stopped" || echo "studio was not running"
