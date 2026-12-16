import asyncio
from database import check_database_connection


async def main():

    count = await check_database_connection()

    print("Database connection successful!")
    print("Total asset records:", count)


asyncio.run(main())