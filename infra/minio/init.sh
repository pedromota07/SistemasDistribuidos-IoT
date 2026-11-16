#!/bin/sh
set -eu

export MC_HOST_local="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@minio:9000"
mc mb --ignore-existing local/fotos
mc anonymous set none local/fotos
