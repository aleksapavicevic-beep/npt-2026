#!/usr/bin/env python3

"""SQL language entry for MySQL 8.0 submissions."""

from cms.grading import Language


__all__ = ["SqlMySQL8"]


class SqlMySQL8(Language):
    """SQL submitted for evaluation on a MySQL 8.0 database."""

    @property
    def name(self):
        """See Language.name."""
        return "SQL / MySQL 8.0"

    @property
    def source_extensions(self):
        """See Language.source_extensions."""
        return [".sql"]

    @property
    def executable_extension(self):
        """See Language.executable_extension."""
        return ".sql"

    def get_compilation_commands(
        self, source_filenames, executable_filename, for_evaluation=True
    ):
        """See Language.get_compilation_commands."""
        if source_filenames[0] != executable_filename:
            return [["/bin/cp", source_filenames[0], executable_filename]]
        return [["/bin/true"]]

    def get_evaluation_commands(self, executable_filename, main=None, args=None):
        """See Language.get_evaluation_commands."""
        return [["/bin/true"]]
