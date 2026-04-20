#!/bin/bash
set -euo pipefail

wait-for-it devdb:5432 -- true

if ! psql --host=devdb --username=postgres --dbname=postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'cmsdb'" | grep -qx 1; then
    createdb --host=devdb --username=postgres cmsdb
fi

if ! psql --host=devdb --username=postgres --dbname=cmsdb -tAc "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'contests'" | grep -qx 1; then
    cmsInitDB
fi

if cmsAddAdmin admin -p admin123; then
    echo "Default admin user created: admin / admin123"
else
    echo "Default admin user 'admin' already exists. No changes were made."
    exit 1
fi

mkdir -p /home/cmsuser/src/.dev
if [ ! -d /home/cmsuser/src/.dev/con_test ]; then
    git clone https://github.com/cms-dev/con_test.git /home/cmsuser/src/.dev/con_test
fi

cd /home/cmsuser/src/.dev/con_test
cmsImportUser --all
cmsImportContest -i .
