#!/bin/bash

# set -x
set -e

STACK_VERSIONS=(16 18 20)

vips_sha256_arg=()
if [ -n "$VIPS_SHA256" ]; then
  vips_sha256_arg=(--build-arg "VIPS_SHA256=${VIPS_SHA256}")
fi

for stack_version in "${STACK_VERSIONS[@]}"; do
  image_name=libvips-heroku-$stack_version:$VIPS_VERSION

  docker build \
    --build-arg VIPS_VERSION=${VIPS_VERSION} \
    "${vips_sha256_arg[@]}" \
    --build-arg STACK_VERSION=${stack_version}\
    -t $image_name \
    container

  mkdir -p build

  docker run --rm -t -v $PWD/build:/build $image_name sh -c 'cp -f /usr/local/vips/build/*.tar.gz /build'
done
