#!/usr/bin/env python3

# Contest Management System - http://cms-dev.github.io/
# Copyright © 2010-2013 Giovanni Mascellani <mascellani@poisson.phc.unipi.it>
# Copyright © 2010-2015 Stefano Maggiolo <s.maggiolo@gmail.com>
# Copyright © 2010-2012 Matteo Boscariol <boscarim@hotmail.com>
# Copyright © 2012-2018 Luca Wehrstedt <luca.wehrstedt@gmail.com>
# Copyright © 2014 Artem Iglikov <artem.iglikov@gmail.com>
# Copyright © 2014 Fabian Gundlach <320pointsguy@gmail.com>
# Copyright © 2016 Myungwoo Chun <mc.tamaki@gmail.com>
# Copyright © 2017 Valentin Rosca <rosca.valentin2012@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""User-related handlers for AWS.

"""

import csv
import io

import tornado.web

from cms.db import Contest, Participation, Submission, Team, User
from cmscommon.crypto import hash_password
from cmscommon.datetime import make_datetime

from .base import BaseHandler, SimpleHandler, require_permission


class UserHandler(BaseHandler):
    @require_permission(BaseHandler.AUTHENTICATED)
    def get(self, user_id):
        user = self.safe_get_item(User, user_id)

        self.r_params = self.render_params()
        self.r_params["user"] = user
        self.r_params["participations"] = \
            self.sql_session.query(Participation)\
                .filter(Participation.user == user)\
                .all()
        self.r_params["unassigned_contests"] = \
            self.sql_session.query(Contest)\
                .filter(Contest.id.notin_(
                    self.sql_session.query(Participation.contest_id)
                        .filter(Participation.user == user)
                        .all()))\
                .all()
        self.render("user.html", **self.r_params)

    @require_permission("all,professor")
    def post(self, user_id):
        fallback_page = self.url("user", user_id)

        user = self.safe_get_item(User, user_id)

        try:
            attrs = user.get_attrs()

            self.get_string(attrs, "first_name")
            self.get_string(attrs, "last_name")
            self.get_string(attrs, "username", empty=None)

            self.get_password(attrs, user.password, False)

            self.get_string(attrs, "email", empty=None)
            self.get_string_list(attrs, "preferred_languages")
            self.get_string(attrs, "timezone", empty=None)

            assert attrs.get("username") is not None, \
                "No username specified."

            # Update the user.
            user.set_attrs(attrs)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
            # Update the user on RWS.
            self.service.proxy_service.reinitialize()
        self.redirect(fallback_page)


class UserListHandler(SimpleHandler("users.html")):
    """Get returns the list of all users, post perform operations on
    a specific user (removing them from CMS).

    """

    REMOVE = "Remove"

    @require_permission("all,professor")
    def post(self):
        user_id: str = self.get_argument("user_id")
        operation: str = self.get_argument("operation")

        if operation == self.REMOVE:
            asking_page = self.url("users", user_id, "remove")
            self.redirect(asking_page)
        else:
            self.service.add_notification(
                make_datetime(), "Invalid operation %s" % operation, "")
            self.redirect(self.url("contests"))


class TeamListHandler(SimpleHandler("teams.html")):
    """Get returns the list of all teams, post perform operations on
    a specific team (removing them from CMS).

    """

    REMOVE = "Remove"

    @require_permission(BaseHandler.AUTHENTICATED)
    def post(self):
        team_id: str = self.get_argument("team_id")
        operation: str = self.get_argument("operation")

        if operation == self.REMOVE:
            asking_page = self.url("teams", team_id, "remove")
            self.redirect(asking_page)
        else:
            self.service.add_notification(
                make_datetime(), "Invalid operation %s" % operation, ""
            )
            self.redirect(self.url("contests"))


class RemoveUserHandler(BaseHandler):
    """Get returns a page asking for confirmation, delete actually removes
    the user from CMS.

    """

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, user_id):
        user = self.safe_get_item(User, user_id)
        submission_query = self.sql_session.query(Submission)\
            .join(Submission.participation)\
            .filter(Participation.user == user)
        participation_query = self.sql_session.query(Participation)\
            .filter(Participation.user == user)

        self.render_params_for_remove_confirmation(submission_query)
        self.r_params["user"] = user
        self.r_params["participation_count"] = participation_query.count()
        self.render("user_remove.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def delete(self, user_id):
        user = self.safe_get_item(User, user_id)

        self.sql_session.delete(user)
        if self.try_commit():
            self.service.proxy_service.reinitialize()

        # Maybe they'll want to do this again (for another user)
        self.write("../../users")


class RemoveTeamHandler(BaseHandler):
    """Get returns a page asking for confirmation, delete actually removes
    the team from CMS.

    """

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, team_id):
        team = self.safe_get_item(Team, team_id)
        participation_query = self.sql_session.query(Participation).filter(
            Participation.team == team
        )

        self.r_params = self.render_params()
        self.r_params["team"] = team
        self.r_params["participation_count"] = participation_query.count()
        self.render("team_remove.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def delete(self, team_id):
        team = self.safe_get_item(Team, team_id)
        try:

            # Remove associations
            self.sql_session.query(Participation).filter(
                Participation.team_id == team_id
            ).update({Participation.team_id: None})

            # delete the team
            self.sql_session.delete(team)
            if self.try_commit():
                self.service.proxy_service.reinitialize()
        except Exception as fallback_error:
            self.service.add_notification(
                make_datetime(), "Error removing team", repr(fallback_error)
            )

        # Maybe they'll want to do this again (for another team)
        self.write("../../teams")


class TeamHandler(BaseHandler):
    """Manage a single team.

    If referred by GET, this handler will return a pre-filled HTML form.
    If referred by POST, this handler will sync the team data with the form's.
    """
    def get(self, team_id):
        team = self.safe_get_item(Team, team_id)

        self.r_params = self.render_params()
        self.r_params["team"] = team
        self.render("team.html", **self.r_params)

    def post(self, team_id):
        fallback_page = self.url("team", team_id)

        team = self.safe_get_item(Team, team_id)

        try:
            attrs = team.get_attrs()

            self.get_string(attrs, "code")
            self.get_string(attrs, "name")

            assert attrs.get("code") is not None, \
                "No team code specified."

            # Update the team.
            team.set_attrs(attrs)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
            # Update the team on RWS.
            self.service.proxy_service.reinitialize()
        self.redirect(fallback_page)


class AddTeamHandler(SimpleHandler("add_team.html")):
    @require_permission("all,professor")
    def post(self):
        fallback_page = self.url("teams", "add")

        try:
            attrs = dict()

            self.get_string(attrs, "code")
            self.get_string(attrs, "name")

            assert attrs.get("code") is not None, \
                "No team code specified."

            # Create the team.
            team = Team(**attrs)
            self.sql_session.add(team)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
            # Create the team on RWS.
            self.service.proxy_service.reinitialize()

        # In case other teams need to be added.
        self.redirect(fallback_page)


class AddParticipationHandler(BaseHandler):
    @require_permission("all,professor")
    def post(self, user_id):
        fallback_page = self.url("user", user_id)

        user = self.safe_get_item(User, user_id)

        try:
            contest_id: str = self.get_argument("contest_id")
            assert contest_id != "null", "Please select a valid contest"
        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        self.contest = self.safe_get_item(Contest, contest_id)
        if not self.can_manage_contest(self.contest):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this contest")

        attrs = {}
        self.get_bool(attrs, "hidden")
        self.get_bool(attrs, "unrestricted")

        # Create the participation.
        participation = Participation(contest=self.contest,
                                      user=user,
                                      hidden=attrs["hidden"],
                                      unrestricted=attrs["unrestricted"])
        self.sql_session.add(participation)

        if self.try_commit():
            # Create the user on RWS.
            self.service.proxy_service.reinitialize()

        # Maybe they'll want to do this again (for another contest).
        self.redirect(fallback_page)


class EditParticipationHandler(BaseHandler):
    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self, user_id):
        fallback_page = self.url("user", user_id)

        user = self.safe_get_item(User, user_id)

        try:
            contest_id: str = self.get_argument("contest_id")
            operation: str = self.get_argument("operation")
            assert contest_id != "null", "Please select a valid contest"
            assert operation in (
                "Remove",
            ), "Please select a valid operation"
        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        self.contest = self.safe_get_item(Contest, contest_id)

        if operation == "Remove":
            # Remove the participation.
            participation = self.sql_session.query(Participation)\
                .filter(Participation.user == user)\
                .filter(Participation.contest == self.contest)\
                .first()
            self.sql_session.delete(participation)

        if self.try_commit():
            # Create the user on RWS.
            self.service.proxy_service.reinitialize()

        # Maybe they'll want to do this again (for another contest).
        self.redirect(fallback_page)

class AddUserHandler(SimpleHandler("add_user.html")):
    @require_permission("all,professor")
    def post(self):
        fallback_page = self.url("users", "add")

        try:
            attrs = dict()

            self.get_string(attrs, "first_name")
            self.get_string(attrs, "last_name")
            self.get_string(attrs, "username", empty=None)

            self.get_password(attrs, None, False)

            self.get_string(attrs, "email", empty=None)

            assert attrs.get("username") is not None, \
                "No username specified."

            self.get_string(attrs, "timezone", empty=None)

            self.get_string_list(attrs, "preferred_languages")

            # Create the user.
            user = User(**attrs)
            self.sql_session.add(user)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
            # Create the user on RWS.
            self.service.proxy_service.reinitialize()
            self.redirect(self.url("user", user.id))
        else:
            self.redirect(fallback_page)

class ImportUsersHandler(SimpleHandler("import_users.html")):

    @require_permission("all,professor")
    def post(self):
        fallback_page = self.url("users", "import")

        if "users" not in self.request.files or \
                len(self.request.files["users"]) == 0:
            
            self.service.add_notification(
                make_datetime(), "No file uploaded",
                "Please upload a CSV file.")
            
            self.redirect(fallback_page)
            return

        try:

            file = self.request.files["users"][0]['body']
            if isinstance(file, bytes):
                raw_csv = file.decode("utf-8-sig")
            else:
                raw_csv = file.read().decode("utf-8-sig")

            stream = io.StringIO(raw_csv)
            reader = csv.DictReader(stream)

            # Extract all fieldnames
            _ = reader.fieldnames
            if reader.fieldnames is not None:
                reader.fieldnames = [h.strip() for h in reader.fieldnames]

        except Exception as e:
            self.service.add_notification(
                make_datetime(), "Invalid file", repr(e))
            self.redirect(fallback_page)
            
            return

        required_headers = {"username", "password"}
        fieldnames = set(reader.fieldnames or [])
        missing_headers = sorted(required_headers - fieldnames)

        if missing_headers:

            self.service.add_notification(
                make_datetime(),
                "Invalid CSV headers",
                "Missing required columns: %s" % ", ".join(missing_headers))
            self.redirect(fallback_page)
            return

        seen_usernames = set()

        for row in reader:
            username = (row.get("username") or "").strip();
            password = (row.get("password") or "").strip();
            contests = [
                        contest.strip()
                        for contest in (row.get("contest") or "").split(",")
                        if contest.strip()
                    ]
            
            if not username:
                continue

            if username in seen_usernames:
                continue

            existing_user = self.sql_session.query(User)\
                .filter(User.username == username)\
                .first()

            def addParticipation(contest_name : str, username : str):
                '''
                    Takes username of the user and its contests list and connects that 
                    same user to all the mentioned contests.
                '''

                user = self.sql_session.query(User).filter(User.username == username).first()

                contest = self.sql_session.query(Contest).filter(Contest.name == contest_name).first()

                if user is None or contest is None:
                    # Nonexisting user/contest
                    return

                existing = (
                            self.sql_session.query(Participation)
                            .filter(Participation.user == user)
                            .filter(Participation.contest == contest)
                            .first()
                        )

                if existing is not None:
                    # Already in table
                    return
                
                participation = Participation(
                    user = user,
                    contest=contest,
                    hidden=False,
                    unrestricted=False
                )

                self.sql_session.add(participation)
                

            if existing_user is not None:
                if len(contests) == 0:
                    continue

                # Add user to listed contests.
                for contest in contests:
                    addParticipation(contest, username)

                continue

            # New users must have a password.
            if not password:
                continue

            preferred_languages = [
                lang.strip()
                for lang in (row.get("preferred_languages") or "").split(",")
                if lang.strip()
            ]

            user = User(
                first_name=(row.get("first_name") or username).strip(),
                last_name=(row.get("last_name") or "").strip(),
                username=username,
                password=hash_password(password),
                email=(row.get("email") or None),
                timezone=(row.get("timezone") or None),
                preferred_languages=preferred_languages,
            )

            self.sql_session.add(user)
            if len(contests) != 0:
                for contest in contests:
                    addParticipation(contest, username)

            seen_usernames.add(username)

        if self.try_commit():

            try:
                self.service.proxy_service.reinitialize()
            except Exception:
                pass

            self.redirect(fallback_page)

        else:
            
            self.service.add_notification(
                make_datetime(), "Error", "Database commit failed.")
            
            self.redirect(fallback_page)
