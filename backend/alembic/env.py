"""Retired. The schema of this application is created by backend/init_db.py.

Migrations were used up to `d47b1c9e3f28` and then abandoned: from that point on
every schema change was written as idempotent DDL in `init_db.py`, which the
backend container runs on every start. The revision files under `versions/` are
kept as the record of how the schema got there, and are no longer replayable --
the two revisions after `d47b1c9e3f28` describe changes the live database
already has, so `alembic upgrade head` would try to add columns that exist.

That failure would be the good case. The bad one is a half-applied revision on a
database holding the whole catalogue, which is why this file refuses to run at
all rather than leaving the outcome to whoever types the command.

To change the schema, add the DDL to `init_db.py`: it must be safe to run again
on a database that already has the change, because it runs on every boot.

The `alembic_version` row left in the database is not read by anything; it
records where migrations stopped.
"""
raise SystemExit(
    "alembic is retired in this project: the schema comes from backend/init_db.py, "
    "which runs on every backend start. Add your DDL there instead -- see the "
    "comment at the top of this file. Running a revision against a database this "
    "application created would fail at best and half-apply at worst."
)
