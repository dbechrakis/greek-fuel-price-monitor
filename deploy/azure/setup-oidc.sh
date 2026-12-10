#!/usr/bin/env bash
# One-time setup that lets the release workflow deploy to Azure with no secret. Run it once, after `az login` and
# after deploy/azure/setup.sh:
#
#   bash deploy/azure/setup-oidc.sh
#
# It creates:
#   - an Entra app registration, github-fuel-deploy, with a service principal
#   - federated credentials that trust GitHub's OIDC tokens for this repository's "production" environment only.
#     GitHub's subject names the owner and repository by name, and newer tokens also by numeric ID. Both forms are
#     registered, so either one signs in.
#   - a Contributor role assignment scoped to the container app fuel-forecast-api alone, not the resource group,
#     which holds other apps.
# It then prints the GitHub settings to add: the "production" environment (deployments from v* tags only) and the
# repository variables the release workflow reads. They are identifiers, not secrets.
#
# Cost: app registrations, federated credentials and role assignments are free.
set -euo pipefail
export MSYS_NO_PATHCONV=1

REPO="dbechrakis/greek-fuel-price-monitor"
ENVIRONMENT_NAME="production"
RESOURCE_GROUP="hotel-api-rg"
APP="fuel-forecast-api"
APP_REGISTRATION="github-fuel-deploy"

echo "Subscription: $(az account show --query name -o tsv)"
read -r OWNER_ID REPO_ID < <(curl -fsS "https://api.github.com/repos/$REPO" | python -c "import json, sys; d = json.load(sys.stdin); print(d['owner']['id'], d['id'])" | tr -d '\r')
SUBJECT_IDS="repo:${REPO%%/*}@$OWNER_ID/${REPO#*/}@$REPO_ID:environment:$ENVIRONMENT_NAME"
SUBJECT_NAMES="repo:$REPO:environment:$ENVIRONMENT_NAME"

CLIENT_ID=$(az ad app list --display-name "$APP_REGISTRATION" --query "[0].appId" -o tsv)
if [ -z "$CLIENT_ID" ]; then
  CLIENT_ID=$(az ad app create --display-name "$APP_REGISTRATION" --query appId -o tsv)
fi
PRINCIPAL_ID=$(az ad sp show --id "$CLIENT_ID" --query id -o tsv 2>/dev/null || az ad sp create --id "$CLIENT_ID" --query id -o tsv)

add_credential() {  # name subject
  if [ -z "$(az ad app federated-credential list --id "$CLIENT_ID" --query "[?name=='$1'].name" -o tsv)" ]; then
    az ad app federated-credential create --id "$CLIENT_ID" --parameters "{
      \"name\": \"$1\",
      \"issuer\": \"https://token.actions.githubusercontent.com\",
      \"subject\": \"$2\",
      \"audiences\": [\"api://AzureADTokenExchange\"]
    }" -o none
  fi
}
add_credential github-production-ids "$SUBJECT_IDS"
add_credential github-production-names "$SUBJECT_NAMES"

APP_ID=$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" --query id -o tsv)
az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "$APP_ID" -o none
FQDN=$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" --query properties.configuration.ingress.fqdn -o tsv)

cat <<DONE

Done. Federated subjects:
  $SUBJECT_IDS
  $SUBJECT_NAMES

Then, on GitHub (https://github.com/$REPO/settings):
  Environments > New environment "$ENVIRONMENT_NAME" > Deployment branches and tags: Selected, add the tag rule v*
  Secrets and variables > Actions > Variables > New repository variable, for each of:
    AZURE_CLIENT_ID        $CLIENT_ID
    AZURE_TENANT_ID        $(az account show --query tenantId -o tsv)
    AZURE_SUBSCRIPTION_ID  $(az account show --query id -o tsv)
    AZURE_RESOURCE_GROUP   $RESOURCE_GROUP
    AZURE_APP_NAME         $APP
    LIVE_URL               https://$FQDN
The next v* tag then deploys and checks the live URL.
DONE
