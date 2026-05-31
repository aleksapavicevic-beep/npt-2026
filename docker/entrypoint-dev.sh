#!/usr/bin/env bash
set -euo pipefail

cd /home/cmsuser/src

echo "=== Waiting for database ==="
wait-for-it devdb:5432 -t 60

echo "=== Ensuring cmsdb exists ==="
createdb -h devdb -U postgres cmsdb 2>/dev/null || true

if ! psql -h devdb -U postgres -d cmsdb -tAc \
    "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'contests'" \
    | grep -qx 1; then
    echo "=== Initializing CMS schema ==="
    cmsInitDB
fi

echo "=== Ensuring demo admin and contest login ==="
python3 - <<'PY'
from cms.db import Admin, Contest, Participation, SessionGen, User
from cmscommon.crypto import hash_password

with SessionGen() as session:
    admin = session.query(Admin).filter(Admin.username == "app").one_or_none()
    if admin is None:
        admin = Admin(
            username="app",
            name="app",
            authentication=hash_password("23123"),
            enabled=True,
            permission_all=True,
            permission_messaging=True,
            permission_professor=False,
        )
        session.add(admin)
    else:
        admin.authentication = hash_password("23123")
        admin.enabled = True
        admin.permission_all = True

    user = session.query(User).filter(User.username == "u1").one_or_none()
    if user is not None:
        user.password = hash_password("p1")

    for contest in session.query(Contest).all():
        contest.allow_password_authentication = True
        contest.ip_autologin = False
        contest.ip_restriction = False

    for participation in session.query(Participation).all():
        if participation.user.username == "u1":
            participation.password = None

    session.commit()
PY

if ! psql -h devdb -U postgres -d cmsdb -tAc "SELECT 1 FROM contests LIMIT 1" | grep -qx 1; then
    echo "=== Importing con_test demo contest ==="
    cmsImportUser --all -L italy_yaml con_test
    cmsImportContest -i -L italy_yaml con_test
    python3 - <<'PY'
from cms.db import Contest, Participation, SessionGen, User
from cmscommon.crypto import hash_password

with SessionGen() as session:
    user = session.query(User).filter(User.username == "u1").one_or_none()
    if user is not None:
        user.password = hash_password("p1")
    for contest in session.query(Contest).all():
        contest.allow_password_authentication = True
        contest.ip_autologin = False
        contest.ip_restriction = False
    for participation in session.query(Participation).all():
        if participation.user.username == "u1":
            participation.password = None
    session.commit()
PY
fi

pids=()
cleanup() {
    for pid in "${pids[@]}"; do
        kill "$pid" 2>/dev/null || true
    done
}
trap cleanup EXIT

start_service() {
    echo "=== Starting $* ==="
    "$@" &
    pids+=("$!")
    sleep 1
}

start_service cmsLogService 0
start_service cmsResourceService 0
start_service cmsChecker 0
start_service cmsScoringService 0
start_service cmsEvaluationService 0 -c ALL
start_service cmsWorker 0
start_service cmsWorker 1
start_service cmsAdminWebServer 0

echo "=== Starting Contest Web Server on port 8888 ==="
exec cmsContestWebServer 0 -c ALL
