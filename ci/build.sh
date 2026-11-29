#!/usr/bin/env sh
set -eu
component=${1:?Specify backend, frontend or nginx}
case "$component" in backend|frontend|nginx) ;; *) echo 'Unknown component' >&2; exit 1;; esac
: "${CI_REGISTRY:?Registry must be enabled in GitLab}"
: "${CI_REGISTRY_IMAGE:?Missing project registry path}"
: "${CI_REGISTRY_USER:?Missing registry user}"
: "${CI_REGISTRY_PASSWORD:?Missing registry job token}"
tag=${CI_COMMIT_TAG:-${CI_COMMIT_SHORT_SHA:?Missing commit SHA}}
case "$tag" in ''|*[!A-Za-z0-9_.-]*) echo 'Invalid Docker tag' >&2; exit 1;; esac
attempt=0
until docker info >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 90 ]; then echo 'DinD did not become ready' >&2; exit 1; fi
    sleep 1
done
printf '%s' "$CI_REGISTRY_PASSWORD" | docker login --username "$CI_REGISTRY_USER" --password-stdin "$CI_REGISTRY"
image="$CI_REGISTRY_IMAGE/$component:$tag"
if [ "$component" = nginx ]; then
    sh nginx/generate-cert.sh
    docker build --secret id=cert_key,src=nginx/ssl/server.key \
      --secret id=cert_crt,src=nginx/ssl/server.crt --tag "$image" nginx
else
    docker build --build-arg "APP_VERSION=$tag" --tag "$image" "$component"
fi
docker push "$image"
printf 'Published %s\n' "$image"
