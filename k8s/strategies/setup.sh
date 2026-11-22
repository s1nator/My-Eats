#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
ns=my-eats-strategies
k=(kubectl --context=minikube -n "$ns")
if [[ $(minikube -p minikube status --format="{{.Host}}" 2>/dev/null || true) != Running ]]; then
  minikube start -p minikube
fi
kubectl --context=minikube wait --for=create namespace/kube-system --timeout=3m
if ! kubectl --context=minikube -n envoy-gateway-system get deploy envoy-gateway >/dev/null 2>&1; then
  helm install my-eats-eg oci://docker.io/envoyproxy/gateway-helm --version v1.7.5 \
    --kube-context minikube -n envoy-gateway-system --create-namespace --wait
fi
kubectl --context=minikube wait -n envoy-gateway-system deploy/envoy-gateway --for=condition=Available --timeout=5m
kubectl --context=minikube create namespace "$ns" --dry-run=client -o yaml | kubectl --context=minikube apply -f -
if ! "${k[@]}" get gatewayclass eg >/dev/null 2>&1; then
  "${k[@]}" apply -f - <<'YAML'
apiVersion: gateway.networking.k8s.io/v1
kind: GatewayClass
metadata:
  name: eg
spec:
  controllerName: gateway.envoyproxy.io/gatewayclass-controller
YAML
fi
if [[ ${IMAGES_READY:-0} != 1 ]]; then
  for v in 1.0.0 2.0.0; do
    docker build --build-arg APP_VERSION="$v" -t "my-eats-backend:$v" backend
    docker save "my-eats-backend:$v" | minikube -p minikube image load -
  done
  docker build -t my-eats-frontend:latest frontend
  docker save my-eats-frontend:latest | minikube -p minikube image load -
fi
if ! "${k[@]}" get secret db-secret >/dev/null 2>&1; then
  password=$(openssl rand -hex 16)
  "${k[@]}" create secret generic db-secret --from-literal=POSTGRES_PASSWORD="$password" \
    --from-literal=POSTGRES_USER=eats_user --from-literal=POSTGRES_DB=My_Eats
fi
password=$("${k[@]}" get secret db-secret -o jsonpath='{.data.POSTGRES_PASSWORD}' | openssl base64 -d -A)
"${k[@]}" create secret generic backend-secret --from-literal=DATABASE_URL="postgresql+asyncpg://eats_user:${password}@db-service:5432/My_Eats" \
  --dry-run=client -o yaml | "${k[@]}" apply -f -
"${k[@]}" apply -f k8s/db/Service.yaml -f k8s/db/StatefulSet.yaml -f k8s/db/Job.yaml
"${k[@]}" wait job/backend-migration-job --for=condition=complete --timeout=5m
"${k[@]}" apply -f k8s/backend/Deployment.yaml -f k8s/backend/Service.yaml -f k8s/frontend
# Candidate uses the same probes and database, with a disjoint selector.
sed -e 's/backend-deployment/backend-green/g' -e 's/backend-1/backend-green/g' \
    -e 's/my-eats-backend:1.0.0/my-eats-backend:2.0.0/' k8s/backend/Deployment.yaml | "${k[@]}" apply -f -
sed -e 's/backend-service/backend-green/g' -e 's/backend-1/backend-green/g' k8s/backend/Service.yaml | "${k[@]}" apply -f -
for d in backend-deployment backend-green frontend-deployment; do
  "${k[@]}" rollout status "deployment/$d" --timeout=3m
done
