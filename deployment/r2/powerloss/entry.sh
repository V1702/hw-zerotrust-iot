#!/bin/sh
# gateway entrypoint for docker-compose.powerloss.yml: install the shim for every
# process in this container, then run the campaign step.
set -eu
sh /repo/deployment/r2/powerloss/install_shim.sh
cd /repo
exec python -m deployment.r2.powerloss_e2e "$@"
