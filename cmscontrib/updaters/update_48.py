#!/usr/bin/env python3

# Contest Management System - http://cms-dev.github.io/
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.

"""A class to update a dump created by CMS.

Used by DumpImporter and DumpUpdater.

Adds professor permissions and contest ownership.

"""


class Updater:

    def __init__(self, data):
        assert data["_version"] == 47
        self.objs = data

    def run(self):
        for k, v in self.objs.items():
            if k.startswith("_"):
                continue
            if v["_class"] == "Admin":
                v.setdefault("permission_professor", False)
            elif v["_class"] == "Contest":
                v.setdefault("admin_id", None)

        return self.objs
