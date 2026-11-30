import os

# The database engine is created when `core.db.base` is imported; creating it needs a well-formed URL but never
# connects, so a placeholder lets tests import code that merely uses the database without needing one.
os.environ.setdefault("DB_URL", "mysql+asyncmy://user:password@localhost/")
os.environ.setdefault("DB_NAME", "test")
