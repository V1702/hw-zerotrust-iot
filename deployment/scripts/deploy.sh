#!/bin/bash
set -euo pipefail
echo "Deploying Hardware Zero-Trust IoT..."
kubectl apply -f deployment/k8s/namespace.yaml
kubectl apply -f deployment/k8s/
echo "Deployment complete."
