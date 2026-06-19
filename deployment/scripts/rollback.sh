#!/bin/bash
set -euo pipefail
DEPLOYMENT=${1:-ztiot-gateway}
echo "Rolling back $DEPLOYMENT..."
kubectl rollout undo deployment/$DEPLOYMENT -n ztiot
kubectl rollout status deployment/$DEPLOYMENT -n ztiot
