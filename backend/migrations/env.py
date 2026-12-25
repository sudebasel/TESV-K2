"""Alembic ortamı. Bağlantı adresi .env içindeki DATABASE_URL'den alınır."""
from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.pipeline import store  # noqa: F401  jobs tablosu metadata'ya kaydolsun
from app.services.cache import Base

url = get_settings().database_url

if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
