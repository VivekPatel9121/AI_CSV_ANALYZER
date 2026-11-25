"""One-time SQLite migration for registered and ephemeral guest user IDs.

Run without arguments to print the proposed mapping. Run with --apply to make
the changes in one transaction; --database may be supplied for a copied DB.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE = PROJECT_ROOT / "data" / "app.db"


def user_mapping(connection: sqlite3.Connection) -> dict[int, int]:
    rows = connection.execute(
        "SELECT id, role, is_guest, created_at FROM users ORDER BY created_at, id"
    ).fetchall()
    admins = sorted(
        (row for row in rows if not row[2] and row[1] == "ADMIN"),
        key=lambda row: (row[3] or "", row[0]),
    )
    registered = [row for row in rows if not row[2]]
    ordered = admins[:1] + sorted(
        (row for row in registered if not admins or row[0] != admins[0][0]),
        key=lambda row: (row[3] or "", row[0]),
    )
    mapping = {row[0]: index for index, row in enumerate(ordered, start=1)}
    guests = sorted((row for row in rows if row[2]), key=lambda row: (row[3] or "", row[0]))
    mapping.update({row[0]: -(index + 1) for index, row in enumerate(guests)})
    return mapping


def references_to_users(connection: sqlite3.Connection) -> list[tuple[str, str]]:
    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    references = []
    for (table,) in tables:
        for foreign_key in connection.execute(f'PRAGMA foreign_key_list("{table}")'):
            if foreign_key[2] == "users" and foreign_key[4] == "id":
                references.append((table, foreign_key[3]))
    return references


def print_mapping(connection: sqlite3.Connection) -> dict[int, int]:
    mapping = user_mapping(connection)
    rows = connection.execute(
        "SELECT id, full_name, username, role, is_guest FROM users ORDER BY id"
    ).fetchall()
    for old_id, full_name, username, role, is_guest in rows:
        kind = "GUEST" if is_guest else role
        print(f"{kind}: {old_id} -> {mapping[old_id]}  {full_name} ({username})")
    refs = references_to_users(connection)
    print("Foreign-key references to users.id:")
    for table, column in refs:
        print(f"  {table}.{column}")
    return mapping


def _case_update(connection: sqlite3.Connection, table: str, column: str, pairs: dict[int, int]) -> None:
    if not pairs:
        return
    cases = " ".join("WHEN ? THEN ?" for _ in pairs)
    placeholders = ", ".join("?" for _ in pairs)
    values = [value for pair in pairs.items() for value in pair]
    connection.execute(
        f'UPDATE "{table}" SET "{column}" = CASE "{column}" {cases} ELSE "{column}" END '
        f'WHERE "{column}" IN ({placeholders})',
        (*values, *pairs.keys()),
    )


def apply_migration(connection: sqlite3.Connection) -> dict[int, int]:
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute("PRAGMA defer_foreign_keys=ON")
        mapping = user_mapping(connection)
        registered = [new for old, new in mapping.items() if not connection.execute(
            "SELECT is_guest FROM users WHERE id=?", (old,)
        ).fetchone()[0]]
        expected_registered = sorted(registered) == list(range(1, len(registered) + 1))
        guests_are_negative = all(new < 0 for old, new in mapping.items() if connection.execute(
            "SELECT is_guest FROM users WHERE id=?", (old,)
        ).fetchone()[0])
        if expected_registered and guests_are_negative and all(old == new for old, new in mapping.items()):
            connection.rollback()
            print("User IDs are already migrated; no changes made.")
            return mapping

        refs = references_to_users(connection)
        existing_ids = [row[0] for row in connection.execute("SELECT id FROM users")]
        temporary_base = max([0, *existing_ids, *mapping.values()]) + len(existing_ids) + 100
        temporary = {old: temporary_base + i for i, old in enumerate(mapping)}
        old_to_temporary = {old: temporary[old] for old in mapping}
        temporary_to_new = {temporary[old]: new for old, new in mapping.items()}

        for table, column in refs:
            _case_update(connection, table, column, old_to_temporary)
        _case_update(connection, "users", "id", old_to_temporary)
        for table, column in refs:
            _case_update(connection, table, column, temporary_to_new)
        _case_update(connection, "users", "id", temporary_to_new)

        max_registered = max((new for old, new in mapping.items() if new > 0), default=0)
        sequence_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
        ).fetchone()
        if sequence_exists:
            connection.execute("DELETE FROM sqlite_sequence WHERE name='users'")
            connection.execute(
                "INSERT INTO sqlite_sequence(name, seq) VALUES ('users', ?)", (max_registered,)
            )

        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if violations or integrity != "ok":
            raise RuntimeError(f"Database validation failed: foreign keys={violations}, integrity={integrity}")
        connection.commit()
        return mapping
    except Exception:
        connection.rollback()
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--apply", action="store_true", help="apply the migration in one transaction")
    args = parser.parse_args()
    connection = sqlite3.connect(args.database)
    try:
        if args.apply:
            print("Before -> after user ID mapping:")
            mapping = apply_migration(connection)
            for old, new in mapping.items():
                print(f"  {old} -> {new}")
            print("Foreign key check: passed")
            print("Integrity check: ok")
        else:
            print("Proposed before -> after user ID mapping:")
            print_mapping(connection)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
