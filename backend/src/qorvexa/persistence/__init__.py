"""SQLite infrastructure shared by every store: connections, transactions, schema versions,
the transactional outbox and backups.

This package is a leaf: standard library only. It knows nothing about domains, the API or solvers;
each bounded context keeps owning its own tables and queries in its own store module.
"""
