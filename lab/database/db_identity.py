"""Is this connection on the kind of file it is taken for?

The hand store and the cash ledger each mark their file with an application
id and a schema version, and each checks the marks only when the file is
opened. An entry that reads a store or writes a ledger on a connection that
was opened earlier reads the marks again through that same connection, on
every call. A mark that differs, cannot be read, or is answered with no row
means the file is not vouched for; nothing is repaired.
"""

import sqlite3

from .hand_store import APPLICATION_ID as STORE_APPLICATION_ID
from .hand_store import SCHEMA_VERSION as STORE_SCHEMA_VERSION


def identity_is(db, application_id: int, schema_version: int) -> bool:
    """False also when either mark cannot be read; no transaction is begun or ended here."""
    try:
        app = db.execute("PRAGMA application_id").fetchone()
        version = db.execute("PRAGMA user_version").fetchone()
    except sqlite3.Error:
        return False
    if app is None or version is None:  # the query was let through but answered with no row
        return False
    return (app[0], version[0]) == (application_id, schema_version)


def source_unverifiable(store) -> bool:
    """True unless the store's connection is open, idle, and on a hand store file of this version.

    A connection inside the caller's transaction is left exactly as it is.
    """
    db = getattr(store, "_db", None)
    if type(db) is not sqlite3.Connection:
        return True
    try:
        if db.in_transaction:
            return True
    except sqlite3.Error:
        return True
    return not identity_is(db, STORE_APPLICATION_ID, STORE_SCHEMA_VERSION)
