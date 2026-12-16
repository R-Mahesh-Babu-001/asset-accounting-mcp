import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    create_async_engine,
)

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing")

engine = create_async_engine(
    DATABASE_URL,
    pool_size=1,
    max_overflow=0,
    pool_pre_ping=True,
    connect_args={
        "ssl": "require"
    },
)


async def execute_query(query: str, params: dict | None = None):
    """
    Execute a fixed, read-only SQL query.
    """

    async with engine.connect() as connection:

        result = await connection.execute(
            text(query),
            params or {}
        )

        return result.mappings().all()


async def check_database_connection():

    query = """
        SELECT
            COUNT(*) AS total_records
        FROM public.asset_accounting_records
    """

    result = await execute_query(query)

    return result[0]["total_records"]