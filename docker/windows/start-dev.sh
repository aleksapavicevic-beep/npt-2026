#!/bin/bash
set -euo pipefail

wait-for-it devdb:5432 -- true

if ! psql --host=devdb --username=postgres --dbname=postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'cmsdb'" | grep -qx 1; then
    createdb --host=devdb --username=postgres cmsdb
fi

if ! psql --host=devdb --username=postgres --dbname=cmsdb -tAc "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'contests'" | grep -qx 1; then
    cmsInitDB
fi

cmsLogService 0 &
exec cmsResourceService -a ALL 0
