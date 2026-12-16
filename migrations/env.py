from alembic import context
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata

with database().connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
