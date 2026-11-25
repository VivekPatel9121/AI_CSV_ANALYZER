"""One-time SQLite migration to give users stable, ordered integer IDs.

Run from the project root with:
  python scripts/migrate_user_ids_once.py --database data/app.db \
    --backup data/app.db.backup-20261118-before-user-id-migration

The script refuses to run without a separate, healthy backup. All data changes
are performed in one SQLite transaction and are rolled back on any failure.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def ensure_user_autoincrement(con: sqlite3.Connection) -> None:
    """Rebuild users with AUTOINCREMENT when the existing schema lacks it."""
    create_sql = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()[0]
    if "AUTOINCREMENT" in create_sql.upper():
        return

    indexes = [row[0] for row in con.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='users' AND sql IS NOT NULL"
    )]
    triggers = [row[0] for row in con.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='users' AND sql IS NOT NULL"
    )]
    replacement = create_sql.replace("CREATE TABLE users", "CREATE TABLE users_new", 1)
    replacement = replacement.replace("id INTEGER NOT NULL,", "id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,", 1)
    replacement = re.sub(r",\s*PRIMARY KEY\s*\(id\)\s*\)$", ")", replacement)
    if replacement == create_sql or "PRIMARY KEY AUTOINCREMENT" not in replacement:
        raise RuntimeError("Could not safely prepare the users table AUTOINCREMENT rebuild.")

    columns = [row[1] for row in con.execute("PRAGMA table_info(users)")]
    column_sql = ", ".join(quote(column) for column in columns)
    con.execute(replacement)
    con.execute(f"INSERT INTO users_new ({column_sql}) SELECT {column_sql} FROM users")
    con.execute("DROP TABLE users")
    con.execute("ALTER TABLE users_new RENAME TO users")
    for index_sql in indexes:
        con.execute(index_sql)
    for trigger_sql in triggers:
        con.execute(trigger_sql)


def migrate(database: Path, backup: Path) -> list[tuple[int, int, str, str]]:
    database = database.resolve()
    backup = backup.resolve()
    if database == backup or not database.is_file():
        raise RuntimeError("Database and backup must be separate existing files.")
    if not backup.is_file():
        raise RuntimeError(f"Required backup does not exist: {backup}")
    with sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True) as backup_db:
        if backup_db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("The required backup failed its integrity check.")

    con = sqlite3.connect(str(database), timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    # SQLite cannot disable FK enforcement during a transaction. The rebuild
    # is still atomic, and foreign_key_check is run before committing it.
    con.execute("PRAGMA foreign_keys=OFF")
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("PRAGMA defer_foreign_keys=ON")
        tables = [row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
        if "users" not in tables:
            raise RuntimeError("The database has no users table.")
        if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Existing foreign-key violations must be resolved before migration.")

        users = list(con.execute(
            "SELECT id, role, is_guest, created_at FROM users ORDER BY created_at, id"
        ))
        admins = [row for row in users if row["role"] == "ADMIN" and not row["is_guest"]]
        if len(admins) != 1:
            raise RuntimeError(f"Expected exactly one non-guest admin; found {len(admins)}.")
        if len({row["id"] for row in users}) != len(users):
            raise RuntimeError("Duplicate user IDs were found.")

        admin = admins[0]
        ordered = [admin] + [row for row in users if row["id"] != admin["id"]]
        mapping = {row["id"]: new_id for new_id, row in enumerate(ordered, start=1)}
        details = [(old_id, new_id, next(row["role"] for row in users if row["id"] == old_id),
                    next(row["created_at"] for row in users if row["id"] == old_id))
                   for old_id, new_id in mapping.items()]

        references: list[tuple[str, str]] = []
        for table in tables:
            for fk in con.execute(f"PRAGMA foreign_key_list({quote(table)})"):
                if fk["table"] == "users" and fk["to"] == "id":
                    references.append((table, fk["from"]))

        # Use negative temporary IDs below every current referenced value, so
        # both PK swaps and immediate UNIQUE constraints remain collision free.
        lowest = min(
            [row["id"] for row in users]
            + [value for table, column in references
               for (value,) in con.execute(
                   f"SELECT {quote(column)} FROM {quote(table)} WHERE {quote(column)} IS NOT NULL"
               )],
            default=0,
        )
        temporary = {old_id: lowest - index - 1 for index, old_id in enumerate(mapping)}

        for table, column in references:
            qtable, qcolumn = quote(table), quote(column)
            for old_id, temp_id in temporary.items():
                con.execute(f"UPDATE {qtable} SET {qcolumn}=? WHERE {qcolumn}=?", (temp_id, old_id))
        for old_id, temp_id in temporary.items():
            con.execute("UPDATE users SET id=? WHERE id=?", (temp_id, old_id))

        for old_id, new_id in mapping.items():
            con.execute("UPDATE users SET id=? WHERE id=?", (new_id, temporary[old_id]))
        for table, column in references:
            qtable, qcolumn = quote(table), quote(column)
            for old_id, new_id in mapping.items():
                con.execute(f"UPDATE {qtable} SET {qcolumn}=? WHERE {qcolumn}=?", (new_id, temporary[old_id]))

        ensure_user_autoincrement(con)
        # AUTOINCREMENT stores its durable high-water mark in sqlite_sequence.
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            if con.execute("SELECT 1 FROM sqlite_sequence WHERE name='users'").fetchone():
                con.execute("UPDATE sqlite_sequence SET seq=? WHERE name='users'", (len(users),))
            else:
                con.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('users', ?)", (len(users),))

        if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Foreign-key check failed after remapping.")
        final_user_ids = tuple(con.execute("SELECT COUNT(*), MIN(id), MAX(id) FROM users").fetchone())
        if final_user_ids != (len(users), 1, len(users)):
            raise RuntimeError("Final user IDs are not contiguous from 1.")
        con.execute("COMMIT")
        return details
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.execute("PRAGMA foreign_keys=ON")
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args()
    rows = migrate(args.database, args.backup)
    print("old_id -> new_id | role | created_at")
    for old_id, new_id, role, created_at in rows:
        print(f"{old_id} -> {new_id} | {role} | {created_at}")
    print(f"Migrated {len(rows)} users. Next SQLite row ID: {len(rows) + 1}.")


if __name__ == "__main__":
    main()
