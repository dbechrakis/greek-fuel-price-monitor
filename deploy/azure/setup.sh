#!/usr/bin/env bash
# One-time Azure setup for the live forecast API. Run it once, by hand, after `az login`, after the first release
# has pushed the image and after the image was set to public on ghcr.io:
#
#   bash deploy/azure/setup.sh
#
# It creates one container app, fuel-forecast-api, pulling the public image ghcr.io/dbechrakis/greek-fuel-price-monitor:latest,
# with external ingress on port 8000, 0.25 vCPU and 0.5 GiB, and scale 0 to 1.
#
# It reuses the resource group and Container Apps environment of the earlier APIs (hotel-api-rg, hotel-api-env,
# logs destination none) and creates them only if they are missing. An environment with no log destination costs
# nothing. The app reads its data from the release asset snapshot.json, so it needs no secret and no database.
#
# Cost: the consumption plan grants 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests per subscription
# per month for free, shared with the other apps of the subscription. With min replicas 0 the app runs only while it
# serves requests. ghcr.io public images cost nothing.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # stop Git Bash on Windows rewriting /subscriptions/... as a file path

IMAGE="ghcr.io/dbechrakis/greek-fuel-price-monitor:latest"
LOCATION="${LOCATION:-germanywestcentral}"  # Azure for Students allows only some regions
RESOURCE_GROUP="hotel-api-rg"
ENVIRONMENT="hotel-api-env"
APP="fuel-forecast-api"

echo "Subscription: $(az account show --query name -o tsv)"
az extension add --name containerapp --upgrade --only-show-errors
az provider register --namespace Microsoft.App --wait

if ! az group show --name "$RESOURCE_GROUP" -o none 2>/dev/null; then
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" -o none
fi
if ! az containerapp env show --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" -o none 2>/dev/null; then
  az containerapp env create --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" --logs-destination none -o none
fi

echo "Creating the container app $APP"
az containerapp create --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --environment "$ENVIRONMENT" --image "$IMAGE" \
  --ingress external --target-port 8000 \
  --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi -o none

FQDN=$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --query properties.configuration.ingress.fqdn -o tsv)

cat <<DONE

Done. Live URL: https://$FQDN
  curl "https://$FQDN/health"
The first request after an idle spell starts a replica and takes several seconds.
Next: bash deploy/azure/setup-oidc.sh
DONE
