import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def database_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        host=os.environ["TRACKER_DB_HOST"],
        database=os.environ["TRACKER_DB_NAME"],
        username=os.environ["TRACKER_DB_USER"],
        password=os.environ["TRACKER_DB_PASSWORD"],
        query={"connect_timeout": "2"},
    )


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    async with sessions() as session:
        yield session


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_async_engine(
        database_url(), pool_pre_ping=True, hide_parameters=True
    )
    app.state.sessions = async_sessionmaker(engine)
    try:
        yield
    finally:
        await engine.dispose()
