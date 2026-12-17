import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from dataclasses import replace
from importlib import reload
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx2
import pytest
from aio_pika.exceptions import DeliveryError, PublishError
from alembic import command as migrations
from pamqp.commands import Basic
from sqlalchemy import event, inspect
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.check_delivery import quota as quota_module
from apps.tracker.src.tracker.check_delivery.dispatcher import dispatch_batch
from apps.tracker.src.tracker.check_delivery.quota import (
    QuotaDecision,
    QuotaStatus,
    RedisQuota,
)
from apps.tracker.src.tracker.core.db import database_url
from apps.tracker.src.tracker.jobs.execution import execute_check
from apps.tracker.src.tracker.jobs.outbox import DeliveryRoute, next_commands
from apps.tracker.src.tracker.jobs.planning import poller
from apps.tracker.src.tracker.projects.runs.finalization import finalize_one
from apps.tracker.src.tracker.projects.runs.policy import QueueClass
from apps.tracker.src.tracker.providers.fake import FakeProvider
from apps.tracker_contract.auth import (
    PROJECTS_READ_SCOPE,
    PROJECTS_WRITE_SCOPE,
    RUNS_WRITE_SCOPE,
)
from apps.tracker_contract.catalog import CatalogCode

from .helpers.observations import (
    FIXTURE,
    OBSERVED_AT,
    RecordingProvider,
    get_check,
    persisted_check,
)
from .helpers.tracker import authorization, command, get_run, post_project, submit
from .helpers.tracker_db import plan, query, run_async
from .tracker_process import process, wait_until

SMALL_ROUTE = DeliveryRoute(CatalogCode.FAKE_MAPS, QueueClass.SMALL)
WORKER_START_TIMEOUT = 90


@asynccontextmanager
async def delivery_sessions():
    engine = create_async_engine(database_url(), hide_parameters=True)
    try:
        yield async_sessionmaker(engine)
    finally:
        await engine.dispose()


def dispatch_one(publish, route=SMALL_ROUTE):
    async def publish_one(delivery):
        publish(delivery)

    async def dispatch():
        async with delivery_sessions() as sessions:
            return await dispatch_batch(sessions, publish_one, route, limit=1)

    return run_async(dispatch())


def accept_run(client, project_headers, project_payload, private_key_pem):
    post_project(
        client,
        project_headers,
        project_payload | {"keywords": FIXTURE["project"]["keywords"]},
    )
    headers = authorization(private_key_pem, RUNS_WRITE_SCOPE, PROJECTS_READ_SCOPE)
    payload = command(["fake_maps"])
    payload["locations"] = payload["locations"][:1]
    payload["locations"][0]["listings"]["fake_maps"] = "fake_place_101"
    response = submit(client, headers, payload)
    assert response.status_code == 202, response.text
    return headers, payload, response.json()["runs"][0]


@pytest.fixture
def accepted(database_client, project_headers, project_payload, private_key_pem):
    return accept_run(
        database_client, project_headers, project_payload, private_key_pem
    )


@pytest.fixture
def planned(schema, accepted):
    _, _, receipt = accepted
    run_id = receipt["run_id"]
    assert run_async(plan(run_id))[0].check_count == 50
    check_id = get_check(schema, run_id, FIXTURE["cases"][0]).id
    query(
        schema,
        "UPDATE requested_jobs SET available_at = now() + interval '1 day' WHERE check_id <> :id",
        {"id": check_id},
    )
    return check_id


@pytest.mark.integration
@pytest.mark.race
def test_automatic_planner_skips_failed_run_then_retries_alongside_another_poller(
    schema,
    database_client,
    accepted,
    monkeypatch,
):
    headers, payload, first = accepted
    second = submit(database_client, headers, payload, "second").json()["runs"][0]
    plan_one = poller.plan_run

    async def fail_one(session, run_id):
        if run_id == UUID(first["run_id"]):
            raise SQLAlchemyError("simulated planning error")
        return await plan_one(session, run_id)

    async def poll():
        engine = create_async_engine(database_url(), hide_parameters=True)
        sessions = async_sessionmaker(engine)
        try:
            with monkeypatch.context() as patch:
                patch.setattr(poller, "plan_run", fail_one)
                cursor = await poller.plan_pending_page(sessions, limit=1)
                assert cursor[1] == UUID(first["run_id"])
                await poller.plan_pending_page(sessions, cursor, limit=1)
            await asyncio.gather(
                poller.plan_pending_page(sessions), poller.plan_pending_page(sessions)
            )
        finally:
            await engine.dispose()

    run_async(poll())
    for receipt in (first, second):
        report = get_run(database_client, headers, receipt)
        assert (
            report["status"],
            report["check_count"],
            report["succeeded_check_count"],
        ) == ("RUNNING", 50, 0)
        [outbox] = query(
            schema,
            """SELECT count(*) AS n FROM requested_jobs AS requested
               JOIN check_jobs AS job ON job.id = requested.check_id
               WHERE job.run_id = :run_id AND requested.attempt_no = 1""",
            {"run_id": receipt["run_id"]},
        )
        assert outbox.n == 50


@pytest.mark.integration
def test_planner_rolls_back_checks_if_outbox_commit_fails(schema, accepted):
    _, _, receipt = accepted
    run_id = receipt["run_id"]
    query(
        schema,
        """CREATE FUNCTION fail_outbox_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'simulated outbox commit failure'; END $$;""",
    )
    query(
        schema,
        """CREATE CONSTRAINT TRIGGER fail_outbox_commit
        AFTER INSERT ON requested_jobs DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION fail_outbox_commit()""",
    )
    with pytest.raises(SQLAlchemyError, match="simulated outbox commit failure"):
        run_async(plan(run_id))
    assert not query(schema, "SELECT id FROM check_jobs")
    assert not query(schema, "SELECT check_id FROM requested_jobs")
    assert query(schema, "SELECT status FROM tracking_runs")[0].status == "PENDING"
    query(schema, "DROP TRIGGER fail_outbox_commit ON requested_jobs")
    assert run_async(plan(run_id))[0].check_count == 50
    assert len(query(schema, "SELECT check_id FROM requested_jobs")) == 50


def publication_time(schema, check_id):
    [row] = query(
        schema,
        "SELECT published_at FROM requested_jobs WHERE check_id = :id AND attempt_no = 1",
        {"id": check_id},
    )
    return row.published_at


@pytest.mark.integration(reuse_schema=True)
def test_dispatch_republishes_same_attempt_after_lost_confirmation(schema, planned):
    sent = []

    def record_publish(delivery):
        sent.append((delivery.check_id, delivery.attempt_no, delivery.delivery_no))

    def fail_before_confirm(delivery):
        record_publish(delivery)
        raise ConnectionError("confirmation lost")

    with pytest.raises(ConnectionError):
        dispatch_one(fail_before_confirm)
    assert publication_time(schema, planned) is None
    assert dispatch_one(record_publish)
    assert publication_time(schema, planned) is not None
    assert not dispatch_one(record_publish)
    assert sent == [(planned, 1, 1), (planned, 1, 1)]
    assert persisted_check(schema, planned).status == "PENDING"


@pytest.mark.integration(reuse_schema=True)
def test_dispatch_batch_records_only_acks_with_one_update(schema, planned):
    query(schema, "UPDATE requested_jobs SET available_at = now() + interval '1 day'")
    commands = query(
        schema,
        """
        UPDATE requested_jobs SET available_at = now() WHERE check_id IN (
            SELECT check_id FROM requested_jobs ORDER BY check_id LIMIT 5
        ) RETURNING check_id
    """,
    )
    first, nack, returned, timed_out, last = sorted(row.check_id for row in commands)
    returned_frame = Basic.Return(
        reply_code=312, reply_text="NO_ROUTE", routing_key="missing"
    )
    failures = {
        nack: DeliveryError(None, Basic.Nack(delivery_tag=2)),
        returned: PublishError(
            SimpleNamespace(delivery=returned_frame), returned_frame
        ),
        timed_out: TimeoutError(),
    }
    updates = []

    async def dispatch():
        all_published = asyncio.Event()
        sent = []
        async with delivery_sessions() as sessions:
            engine = sessions.kw["bind"].sync_engine

            @event.listens_for(engine, "before_cursor_execute")
            def record_update(
                _connection, _cursor, statement, _parameters, _context, _many
            ):
                if statement.startswith("UPDATE requested_jobs"):
                    updates.append(statement)

            async def publish(command):
                assert engine.pool.checkedout() == 0
                sent.append(command.check_id)
                if len(sent) == 5:
                    all_published.set()
                await asyncio.wait_for(all_published.wait(), timeout=2)
                if command.check_id in failures:
                    raise failures[command.check_id]

            with pytest.raises(DeliveryError):
                await dispatch_batch(sessions, publish, SMALL_ROUTE, limit=5)
        assert sent == [first, nack, returned, timed_out, last]

    run_async(dispatch())
    assert len(updates) == 1
    assert {
        row.check_id
        for row in query(
            schema, "SELECT check_id FROM requested_jobs WHERE published_at IS NOT NULL"
        )
    } == {first, last}


@pytest.mark.integration
def test_dispatch_retries_acknowledged_command_after_update_commit_fails(
    schema, planned
):
    query(
        schema,
        """
        CREATE FUNCTION fail_publication_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'simulated publication commit failure'; END $$;
    """,
    )
    query(
        schema,
        """
        CREATE CONSTRAINT TRIGGER fail_publication_commit
        AFTER UPDATE ON requested_jobs DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION fail_publication_commit()
    """,
    )
    sent = []
    with pytest.raises(SQLAlchemyError, match="simulated publication commit failure"):
        dispatch_one(sent.append)
    assert publication_time(schema, planned) is None
    query(schema, "DROP TRIGGER fail_publication_commit ON requested_jobs")
    assert dispatch_one(sent.append)
    assert publication_time(schema, planned) is not None
    assert len(sent) == 2 and sent[0] == sent[1]


@pytest.mark.integration(reuse_schema=True)
def test_dispatch_skips_superseded_and_completed_commands(schema, planned):
    query(
        schema, "UPDATE check_jobs SET attempt_no = 2 WHERE id = :id", {"id": planned}
    )
    assert not dispatch_one(lambda *_: pytest.fail("stale command"))
    query(
        schema, "UPDATE check_jobs SET attempt_no = 1 WHERE id = :id", {"id": planned}
    )
    with Session(schema[1]) as session:
        execute_check(session, planned, 1, FakeProvider(), top_n=FIXTURE["top_n"])
    assert not dispatch_one(lambda *_: pytest.fail("completed check"))
    assert publication_time(schema, planned) is None


@pytest.mark.integration
@pytest.mark.race
def test_early_and_concurrent_delivery_preserve_one_observation(schema, planned):
    engine = schema[1]
    started, finish = Event(), Event()

    def worker():
        with Session(engine) as session:

            def block_search():
                assert not session.in_transaction()
                started.set()
                assert finish.wait(8)

            execute_check(
                session,
                planned,
                1,
                RecordingProvider(
                    FakeProvider(),
                    before_search=block_search,
                ),
                top_n=FIXTURE["top_n"],
            )

    with Session(engine) as session, ThreadPoolExecutor(max_workers=1) as pool:

        def publish(delivery):
            future = pool.submit(worker)
            duplicate = RecordingProvider(FakeProvider(clock=lambda: OBSERVED_AT))
            try:
                assert started.wait(8)
                assert publication_time(schema, planned) is None
                assert persisted_check(schema, planned).status == "PENDING"
                with Session(engine) as delivery_session:
                    execute_check(
                        delivery_session,
                        delivery.check_id,
                        delivery.attempt_no,
                        duplicate,
                        top_n=FIXTURE["top_n"],
                    )
                assert len(duplicate.requests) == 1
            finally:
                finish.set()
            future.result(timeout=8)

        assert dispatch_one(publish)
        assert publication_time(schema, planned) is not None
        replay = RecordingProvider(FakeProvider())
        execute_check(session, planned, 1, replay, top_n=FIXTURE["top_n"])
        assert not replay.requests
    row = persisted_check(schema, planned)
    assert (row.status, row.rank, row.observed_at) == ("SUCCEEDED", 2, OBSERVED_AT)


@pytest.mark.integration(reuse_schema=True)
@pytest.mark.parametrize("defer_first", [False, True])
def test_delivery_failure_schedules_next_attempt_and_preserves_history(
    schema, planned, defer_first
):
    with Session(schema[1]) as session:
        assert dispatch_one(lambda *_: None)
        failing = RecordingProvider(
            FakeProvider(temporary_failure_case=FIXTURE["cases"][0]["id"])
        )
        delivery_no = 1
        if defer_first:
            execute_check(
                session,
                planned,
                1,
                failing,
                top_n=FIXTURE["top_n"],
                quota=FixedQuota(5),
            )
            assert not failing.requests
            query(
                schema,
                "UPDATE requested_jobs SET available_at = now() WHERE check_id = :id",
                {"id": planned},
            )
            published = []
            assert dispatch_one(published.append)
            [delivery] = published
            assert (delivery.attempt_no, delivery.delivery_no) == (1, 2)
            delivery_no = delivery.delivery_no
        execute_check(
            session,
            planned,
            1,
            failing,
            top_n=FIXTURE["top_n"],
            delivery_no=delivery_no,
        )
        assert len(failing.requests) == 1
        assert persisted_check(schema, planned).status == "PENDING"
        assert persisted_check(schema, planned).check_id is None
        assert not dispatch_one(lambda *_: pytest.fail("retry published early"))
        [failed, retry] = query(
            schema,
            """
            SELECT attempt_no, delivery_no, error_code, available_at - now() AS delay
            FROM requested_jobs WHERE check_id = :id ORDER BY attempt_no
        """,
            {"id": planned},
        )
        assert (failed.attempt_no, failed.delivery_no, failed.error_code) == (
            1,
            delivery_no,
            "TEMPORARY_PROVIDER_ERROR",
        )
        assert (retry.attempt_no, retry.delivery_no) == (2, 1)
        assert 0 < retry.delay.total_seconds() <= 5.5
        query(
            schema,
            "UPDATE requested_jobs SET available_at = now() WHERE attempt_no = 2",
        )
        execute_check(session, planned, 2, FakeProvider(), top_n=FIXTURE["top_n"])
    assert persisted_check(schema, planned).status == "SUCCEEDED"


@pytest.mark.integration
def test_failed_delivery_commit_has_no_observation_and_can_be_replayed(schema, planned):
    query(
        schema,
        """CREATE FUNCTION fail_delivery_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'simulated delivery commit failure'; END $$;
    """,
    )
    query(
        schema,
        """CREATE CONSTRAINT TRIGGER fail_delivery_commit
        AFTER INSERT ON position_observations DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION fail_delivery_commit()
    """,
    )
    with Session(schema[1]) as session:
        assert dispatch_one(lambda *_: None)

        def verify_search():
            assert not session.in_transaction()

        provider = RecordingProvider(FakeProvider(), before_search=verify_search)
        with pytest.raises(DBAPIError, match="simulated delivery commit failure"):
            execute_check(session, planned, 1, provider, top_n=FIXTURE["top_n"])
        assert len(provider.requests) == 1
        assert persisted_check(schema, planned).status == "PENDING"
        assert persisted_check(schema, planned).check_id is None
        query(schema, "DROP TRIGGER fail_delivery_commit ON position_observations")
        execute_check(session, planned, 1, FakeProvider(), top_n=FIXTURE["top_n"])
    assert persisted_check(schema, planned).status == "SUCCEEDED"


@pytest.mark.integration(reuse_schema=True)
def test_stale_attempt_cannot_call_provider_or_commit_observation(schema, planned):
    def supersede_attempt():
        query(
            schema,
            "UPDATE check_jobs SET attempt_no = 2 WHERE id = :id",
            {"id": planned},
        )

    with Session(schema[1]) as session:
        provider = RecordingProvider(FakeProvider(), before_search=supersede_attempt)
        assert (
            execute_check(session, planned, 1, provider, top_n=FIXTURE["top_n"]) is None
        )
        assert len(provider.requests) == 1
        assert (
            execute_check(session, planned, 1, provider, top_n=FIXTURE["top_n"]) is None
        )
        assert len(provider.requests) == 1
    assert persisted_check(schema, planned).status == "PENDING"
    assert persisted_check(schema, planned).check_id is None


class FixedQuota:
    def __init__(self, delay, ready=None):
        self.delay = delay
        self.ready = ready

    def wait_seconds(self, catalog, queue_class):
        if self.ready is not None:
            self.ready.wait(timeout=5)
        return self.delay


@pytest.mark.integration
@pytest.mark.race
@pytest.mark.parametrize("superseded", [False, True])
def test_slot_wait_preserves_delivery_and_rechecks_after_waking(
    schema, planned, monkeypatch, superseded
):
    assert dispatch_one(lambda _: None)
    provider = RecordingProvider(FakeProvider())
    worker = RedisQuota(Mock())
    worker.acquire = Mock(
        side_effect=[
            QuotaDecision(QuotaStatus.RATE_LIMITED, 0.1),
            QuotaDecision(QuotaStatus.ALLOWED, 0),
        ]
    )

    def wait(delay):
        assert delay == 0.1
        assert not session.in_transaction()
        if superseded:
            with Session(schema[1]) as duplicate:
                execute_check(
                    duplicate, planned, 1, provider, top_n=10, quota=FixedQuota(5)
                )

    monkeypatch.setattr(quota_module, "sleep", wait)
    with Session(schema[1]) as session:
        result = execute_check(session, planned, 1, provider, top_n=10, quota=worker)
    assert (result is None) == superseded
    assert len(provider.requests) == (0 if superseded else 1)
    [delivery] = query(
        schema,
        """
        SELECT attempt_no, delivery_no, published_at IS NOT NULL AS published
        FROM requested_jobs WHERE check_id = :id
        """,
        {"id": planned},
    )
    expected = (1, 2, False) if superseded else (1, 1, True)
    assert tuple(delivery.values()) == expected


@pytest.mark.integration
@pytest.mark.race
def test_quota_deferral_race_and_late_confirm_change_only_one_delivery(schema, planned):
    ready = Barrier(2)

    def defer():
        with Session(schema[1]) as session:
            provider = RecordingProvider(FakeProvider())
            assert (
                execute_check(
                    session, planned, 1, provider, top_n=10, quota=FixedQuota(5, ready)
                )
                is None
            )
            assert not provider.requests

    def confirm_late(delivery):
        assert delivery.delivery_no == 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(defer), pool.submit(defer)
            first.result(timeout=8)
            second.result(timeout=8)

    assert dispatch_one(confirm_late)
    assert not dispatch_one(lambda *_: pytest.fail("published before available_at"))
    [row] = query(
        schema,
        """
        SELECT attempt_no, delivery_no, published_at, available_at > now() AS deferred
        FROM requested_jobs WHERE check_id = :id
    """,
        {"id": planned},
    )
    assert tuple(row.values()) == (1, 2, None, True)


@pytest.mark.integration
@pytest.mark.race
@pytest.mark.parametrize("returns_success", [True, False])
def test_provider_result_races_deferral_of_same_attempt(
    schema, planned, returns_success
):
    def defer_duplicate():
        with Session(schema[1]) as session:
            execute_check(
                session, planned, 1, FakeProvider(), top_n=10, quota=FixedQuota(5)
            )

    failing_case = None if returns_success else FIXTURE["cases"][0]["id"]
    provider = RecordingProvider(
        FakeProvider(temporary_failure_case=failing_case), before_search=defer_duplicate
    )
    with Session(schema[1]) as session:
        result = execute_check(session, planned, 1, provider, top_n=10)
    assert (result is not None) == returns_success
    assert persisted_check(schema, planned).status == (
        "SUCCEEDED" if returns_success else "PENDING"
    )
    [command] = query(
        schema,
        """
        SELECT attempt_no, delivery_no, error_code FROM requested_jobs WHERE check_id = :id
    """,
        {"id": planned},
    )
    assert tuple(command.values()) == (1, 2, None)


@pytest.mark.integration(reuse_schema=True)
def test_three_temporary_errors_fail_without_observation(schema, planned):
    failing = FakeProvider(temporary_failure_case=FIXTURE["cases"][0]["id"])
    with Session(schema[1]) as session:
        for attempt in (1, 2, 3):
            query(
                schema,
                """
                UPDATE requested_jobs SET available_at = now() WHERE check_id = :id AND attempt_no = :attempt
            """,
                {"id": planned, "attempt": attempt},
            )
            assert execute_check(session, planned, attempt, failing, top_n=10) is None
        assert not dispatch_one(lambda *_: pytest.fail("unexpected fourth attempt"))
    row = persisted_check(schema, planned)
    assert (row.status, row.check_id) == ("FAILED", None)
    assert [
        row.error_code
        for row in query(
            schema,
            """
        SELECT error_code FROM requested_jobs WHERE check_id = :id ORDER BY attempt_no
    """,
            {"id": planned},
        )
    ] == ["TEMPORARY_PROVIDER_ERROR"] * 3


@pytest.mark.integration(reuse_schema=True)
def test_old_published_command_can_succeed_and_finalizer_closes_lost_checks(
    schema,
    planned,
    accepted,
    database_client,
):
    headers, _, receipt = accepted
    query(
        schema,
        """
        UPDATE requested_jobs SET published_at = now() - interval '121 seconds' WHERE check_id = :id
    """,
        {"id": planned},
    )
    with Session(schema[1]) as session:
        assert execute_check(session, planned, 1, FakeProvider(), top_n=10) is not None
        assert not finalize_one(session)
    [second] = query(
        schema,
        """
        SELECT check_id FROM requested_jobs WHERE check_id <> :id LIMIT 1
    """,
        {"id": planned},
    )
    query(
        schema,
        "UPDATE requested_jobs SET available_at = now() WHERE check_id = :id",
        {"id": second.check_id},
    )

    def finalize_during_search():
        query(schema, "UPDATE tracking_runs SET deadline_at = now()")
        with Session(schema[1]) as session:
            assert finalize_one(session)
            assert not finalize_one(session)

    provider = RecordingProvider(FakeProvider(), before_search=finalize_during_search)
    with Session(schema[1]) as session:
        assert execute_check(session, second.check_id, 1, provider, top_n=10) is None
        assert not dispatch_one(lambda *_: pytest.fail("expired check"))
    [failed] = query(
        schema,
        """
        SELECT count(*) FROM check_jobs WHERE status = 'FAILED' AND failure_code = 'RUN_DEADLINE_EXCEEDED'
    """,
    )
    assert failed.count == 49
    read = get_run(database_client, headers, receipt)
    assert (read["status"], read["succeeded_check_count"]) == ("PARTIAL_FAILED", 1)
    assert read["finished_at"]


@pytest.mark.integration
@pytest.mark.race
@pytest.mark.parametrize("early", [True, False])
def test_finalizer_race_finishes_only_once(schema, planned, early):
    if early:
        query(schema, "UPDATE requested_jobs SET available_at = now()")
        checks = query(schema, "SELECT check_id FROM requested_jobs")
        with Session(schema[1]) as session:
            for check in checks:
                assert (
                    execute_check(session, check.check_id, 1, FakeProvider(), top_n=10)
                    is not None
                )
    else:
        query(schema, "UPDATE tracking_runs SET deadline_at = now()")

    def finalize():
        with Session(schema[1]) as session:
            return finalize_one(session)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: finalize(), range(2))) == [False, True]
    [row] = query(schema, "SELECT status, finished_at, deadline_at FROM tracking_runs")
    assert row.status == ("COMPLETED" if early else "FAILED")
    assert (row.finished_at < row.deadline_at) == early


@pytest.mark.migration
def test_v010_migration_requeues_open_attempts_and_refuses_incompatible_downgrade(
    schema, planned
):
    _, _, config = schema
    query(
        schema, "UPDATE check_jobs SET attempt_no = 2 WHERE id = :id", {"id": planned}
    )
    query(
        schema,
        """
        INSERT INTO requested_jobs (check_id, attempt_no, delivery_no, published_at)
        VALUES (:id, 2, 4, now())
    """,
        {"id": planned},
    )
    migrations.downgrade(config, "0008")
    [command] = query(
        schema,
        """
        SELECT attempt_no, published_at FROM requested_jobs WHERE check_id = :id AND attempt_no = 2
    """,
        {"id": planned},
    )
    assert tuple(command.values()) == (2, None)
    migrations.upgrade(config, "0009")
    [run] = query(
        schema, "SELECT queue_class, deadline_at > now() AS has_time FROM tracking_runs"
    )
    assert tuple(run.values()) == ("small", True)
    [command] = query(
        schema,
        """
        SELECT delivery_no, published_at FROM requested_jobs WHERE check_id = :id AND attempt_no = 2
    """,
        {"id": planned},
    )
    assert tuple(command.values()) == (1, None)
    query(
        schema,
        """
        UPDATE check_jobs SET status = 'FAILED', failure_code = 'TEMPORARY_PROVIDER_ERROR' WHERE id = :id
    """,
        {"id": planned},
    )
    with pytest.raises(DBAPIError, match="Cannot downgrade to 0008"):
        migrations.downgrade(config, "0008")
    assert (
        query(schema, "SELECT version_num FROM alembic_version")[0].version_num
        == "0009"
    )


@pytest.mark.migration
def test_delivery_migration_preserves_observations_and_rebuilds_unfinished_commands(
    schema, planned
):
    _, engine, config = schema
    with Session(engine) as session:
        assert dispatch_one(lambda *_: None)
        execute_check(
            session,
            planned,
            1,
            FakeProvider(clock=lambda: OBSERVED_AT),
            top_n=FIXTURE["top_n"],
        )

    before = persisted_check(schema, planned)
    jobs = query(schema, "SELECT id, run_id FROM check_jobs ORDER BY id")
    runs = query(schema, "SELECT id, status, started_at FROM tracking_runs ORDER BY id")
    migrations.downgrade(config, "0007")
    assert not inspect(engine).has_table("requested_jobs")
    pending = query(
        schema, "SELECT id FROM check_jobs WHERE status = 'PENDING' ORDER BY id"
    )
    assert len(pending) == 49
    for row, transition in zip(
        pending[:3],
        (
            "status = 'DISPATCHING', dispatch_token = gen_random_uuid(), dispatch_until = now()",
            "status = 'QUEUED'",
            "status = 'RUNNING', lease_token = gen_random_uuid()",
        ),
        strict=True,
    ):
        query(
            schema, f"UPDATE check_jobs SET {transition} WHERE id = :id", {"id": row.id}
        )

    for cycle in range(2):
        migrations.upgrade(config, "head")
        assert persisted_check(schema, planned) == before
        assert query(schema, "SELECT id, run_id FROM check_jobs ORDER BY id") == jobs
        assert (
            query(
                schema, "SELECT id, status, started_at FROM tracking_runs ORDER BY id"
            )
            == runs
        )
        assert (
            query(
                schema, "SELECT id FROM check_jobs WHERE status = 'PENDING' ORDER BY id"
            )
            == pending
        )
        commands = query(
            schema,
            "SELECT check_id, attempt_no, published_at FROM requested_jobs ORDER BY check_id",
        )
        assert [
            (row.check_id, row.attempt_no, row.published_at) for row in commands
        ] == [(row.id, 1, None) for row in pending]
        if cycle == 0:
            migrations.downgrade(config, "0007")
            assert not inspect(engine).has_table("requested_jobs")
    migrations.check(config)


@pytest.mark.delivery
@pytest.mark.e2e
@pytest.mark.slow
@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1",
    reason="requires RabbitMQ and Linux prefork",
)
def test_post_to_real_celery_worker_without_manual_planning(
    schema,
    tracker_over_http,
    project_headers,
    project_payload,
    private_key_pem,
    monkeypatch,
    tmp_path,
):

    prefix = f"tracking.test.{uuid4().hex}"
    monkeypatch.setenv("TRACKER_CHECK_QUEUE_PREFIX", prefix)
    from apps.tracker.src.tracker.check_delivery import celery_app
    from apps.tracker.src.tracker.check_delivery.publisher import connect_publisher

    broker = reload(celery_app)
    queue = broker.queue_name(SMALL_ROUTE)
    worker_log = tmp_path / "worker.log"

    async def publish_without_recording_confirmation():
        async with delivery_sessions() as sessions, sessions.begin() as session:
            batch = await next_commands(session, SMALL_ROUTE, limit=3)
        async with connect_publisher(SMALL_ROUTE.catalog) as publisher:
            missing = DeliveryRoute(CatalogCode.YANDEX_MAPS, QueueClass.SMALL)
            with pytest.raises(PublishError):
                await publisher.publish(replace(batch[0], route=missing))
            await asyncio.gather(*(publisher.publish(command) for command in batch))
        return batch[0]

    def publications():
        return query(
            schema,
            "SELECT count(*) AS n FROM requested_jobs WHERE published_at IS NOT NULL",
        )[0].n

    def ready_count():
        with broker.app.connection_for_read() as connection:
            return (
                broker.app.amqp.queues[queue](connection.default_channel)
                .queue_declare(passive=True)
                .message_count
            )

    try:
        with httpx2.Client(
            base_url=tracker_over_http, timeout=5, trust_env=False
        ) as client:
            _, _, receipt = accept_run(
                client, project_headers, project_payload, private_key_pem
            )

            def report():
                headers = authorization(private_key_pem, PROJECTS_READ_SCOPE)
                return get_run(client, headers, receipt)

            assert receipt["status"] == "PENDING"
            initial = report()
            assert (initial["check_count"], initial["succeeded_check_count"]) == (0, 0)

            run_id = receipt["run_id"]
            with process(
                "tracker.jobs.planning.poller", tmp_path / "planner.log"
            ) as planner_proc:
                wait_until(
                    lambda: report()["check_count"] == 50,
                    planner_proc,
                )

            assert publications() == 0
            first = run_async(publish_without_recording_confirmation())
            assert publication_time(schema, first.check_id) is None

            with process(
                "tracker.check_delivery.dispatcher", tmp_path / "dispatcher.log"
            ) as dispatcher:
                wait_until(lambda: publications() == 27, dispatcher)
                assert ready_count() == 30
                assert (
                    query(
                        schema,
                        "SELECT count(*) AS n FROM requested_jobs WHERE published_at IS NULL",
                    )[0].n
                    == 23
                )
                planned_report = report()
                assert (
                    planned_report["check_count"],
                    planned_report["succeeded_check_count"],
                ) == (50, 0)

                if os.getenv("RUN_TRACKER_LONG_DELIVERY_WAIT") == "1":
                    time.sleep(121)
                    assert dispatcher.poll() is None
                    assert publication_time(schema, first.check_id) is not None
                    assert ready_count() == 30
                    assert publications() == 27

                with (
                    process(
                        "celery",
                        worker_log,
                        "-A",
                        "tracker.check_delivery.celery_app",
                        "worker",
                        "--loglevel=INFO",
                        "--hostname",
                        f"{queue}@%h",
                        "-Q",
                        queue,
                    ) as worker,
                    process(
                        "tracker.projects.runs.finalization", tmp_path / "finalizer.log"
                    ) as finalizer,
                ):
                    wait_until(
                        lambda: worker_ready(worker_log),
                        dispatcher,
                        worker,
                        finalizer,
                        timeout=WORKER_START_TIMEOUT,
                    )
                    wait_until(
                        lambda: report()["status"] == "COMPLETED",
                        dispatcher,
                        worker,
                        finalizer,
                        timeout=45,
                    )
                    assert report()["succeeded_check_count"] == 50
                    wait_until(
                        lambda: publications() == 50, dispatcher, worker, finalizer
                    )
                    assert (
                        query(
                            schema, "SELECT count(*) AS n FROM position_observations"
                        )[0].n
                        == 50
                    )
                    example = get_check(schema, run_id, FIXTURE["cases"][0]).id
                    before = persisted_check(schema, example)
                    with broker.app.producer_or_acquire() as producer:
                        for check_id, attempt_no in [
                            (str(example), 1),
                            (str(example), 2),
                            ("bad-id", 1),
                            (str(uuid4()), 1),
                            (str(example), True),
                        ]:
                            task_id = broker.app.send_task(
                                broker.TASK_NAME,
                                args=[check_id, attempt_no, 1],
                                queue=queue,
                                producer=producer,
                                mandatory=True,
                                timeout=5,
                                confirm_timeout=5,
                            ).id
                            wait_until(
                                lambda: (
                                    f"Task {broker.TASK_NAME}[{task_id}] succeeded"
                                    in worker_log.read_text(encoding="utf-8")
                                ),
                                worker,
                            )
                    assert persisted_check(schema, example) == before
                    assert (
                        query(
                            schema, "SELECT max(attempt_no) AS attempt FROM check_jobs"
                        )[0].attempt
                        == 1
                    )
                    assert report()["succeeded_check_count"] == 50
                    assert (
                        query(
                            schema, "SELECT count(*) AS n FROM position_observations"
                        )[0].n
                        == 50
                    )
    finally:
        delete_test_queues(broker)


def delete_test_queues(broker):
    with broker.app.connection_for_write() as connection:
        for queue in [*broker.app.amqp.queues.values(), broker.dead_queue]:
            bound = queue(connection.default_channel)
            bound.queue_declare()
            bound.delete()


def worker_ready(log_path):
    return any(
        line.endswith(" ready.")
        for line in log_path.read_text(encoding="utf-8").splitlines()
    )


@pytest.mark.delivery
@pytest.mark.chaos
@pytest.mark.e2e
@pytest.mark.slow
@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1",
    reason="requires RabbitMQ and Linux prefork",
)
@pytest.mark.parametrize(
    "mode", ["lost", "timeout", "always-lost", "database", "temporary"]
)
def test_real_worker_records_or_redelivers_failures(
    schema, planned, tmp_path, monkeypatch, mode
):
    prefix = f"tracking.fault.{uuid4().hex}"
    calls = tmp_path / "calls.txt"
    worker_log = tmp_path / "worker.log"
    monkeypatch.setenv("TRACKER_CHECK_QUEUE_PREFIX", prefix)
    monkeypatch.setenv("POSITIONTRACKER_TEST_WORKER_FAULT", mode)
    monkeypatch.setenv("POSITIONTRACKER_TEST_CALLS", str(calls))
    from apps.tracker.src.tracker.check_delivery import celery_app

    broker = reload(celery_app)
    route = DeliveryRoute(CatalogCode.FAKE_MAPS, QueueClass.SMALL)
    queue = broker.queue_name(route)
    if mode == "database":
        query(schema, "CREATE SEQUENCE observation_commit_calls")
        query(
            schema,
            """
            CREATE FUNCTION fail_first_commit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF nextval('observation_commit_calls') = 1 THEN
                    RAISE EXCEPTION 'simulated connection failure' USING ERRCODE = '08006';
                END IF;
                RETURN NEW;
            END $$
        """,
        )
        query(
            schema,
            """
            CREATE CONSTRAINT TRIGGER fail_first_commit AFTER INSERT ON position_observations
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_first_commit()
        """,
        )

    def dead_count():
        with broker.app.connection_for_read() as connection:
            return (
                broker.dead_queue(connection.default_channel)
                .queue_declare(passive=True)
                .message_count
            )

    try:
        with broker.app.producer_or_acquire() as producer:

            def publish(delivery):
                limits = (
                    {"time_limit": 6, "soft_time_limit": 3} if mode == "timeout" else {}
                )
                broker.app.send_task(
                    broker.TASK_NAME,
                    args=[
                        str(delivery.check_id),
                        delivery.attempt_no,
                        delivery.delivery_no,
                    ],
                    queue=queue,
                    producer=producer,
                    declare=[broker.dead_queue, broker.app.amqp.queues[queue]],
                    mandatory=True,
                    **limits,
                )

            assert dispatch_one(publish, route)
        with ExitStack() as stack:
            worker = stack.enter_context(
                process(
                    "celery",
                    worker_log,
                    "-A",
                    "tests.tracker_worker_faults",
                    "worker",
                    "--loglevel=INFO",
                    "-Q",
                    queue,
                )
            )
            children = [worker]
            if mode == "temporary":
                children.append(
                    stack.enter_context(
                        process(
                            "tracker.check_delivery.dispatcher",
                            tmp_path / "dispatcher.log",
                        )
                    )
                )
            wait_until(
                lambda: worker_ready(worker_log),
                *children,
                timeout=WORKER_START_TIMEOUT,
            )
            if mode == "always-lost":
                wait_until(lambda: dead_count() == 1, worker, timeout=45)
                assert persisted_check(schema, planned).status == "PENDING"
                assert len(calls.read_text().splitlines()) >= 3
                query(schema, "UPDATE tracking_runs SET deadline_at = now()")
                with Session(schema[1]) as session:
                    assert finalize_one(session)
                assert persisted_check(schema, planned).status == "FAILED"
            else:
                wait_until(
                    lambda: persisted_check(schema, planned).status == "SUCCEEDED",
                    *children,
                    timeout=45,
                )
                workers = calls.read_text().splitlines()
                assert len(workers) == 2
                if mode in {"lost", "timeout"}:
                    assert len(set(workers)) == 2
                assert dead_count() == 0
            commands = query(
                schema,
                """
                SELECT attempt_no, delivery_no, error_code FROM requested_jobs
                WHERE check_id = :id ORDER BY attempt_no
            """,
                {"id": planned},
            )
            assert [tuple(command.values()) for command in commands] == (
                [(1, 1, "TEMPORARY_PROVIDER_ERROR"), (2, 1, None)]
                if mode == "temporary"
                else [(1, 1, None)]
            )
    finally:
        delete_test_queues(broker)


@pytest.mark.delivery
@pytest.mark.e2e
@pytest.mark.slow
@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1", reason="requires RabbitMQ and Redis"
)
def test_small_run_finishes_while_same_catalog_bulk_keeps_running(
    schema,
    database_client,
    tmp_path,
    monkeypatch,
    project_headers,
    project_payload,
    private_key_pem,
):
    monkeypatch.setenv("TRACKER_CHECK_QUEUE_PREFIX", f"tracking.sizes.{uuid4().hex}")
    from apps.tracker.src.tracker.check_delivery import celery_app

    broker = reload(celery_app)
    catalog = CatalogCode.FAKE_MAPS
    small_queue = broker.queue_name(DeliveryRoute(catalog, QueueClass.SMALL))
    bulk_queue = broker.queue_name(DeliveryRoute(catalog, QueueClass.BULK))
    post_project(
        database_client,
        project_headers,
        project_payload
        | {
            "keywords": [f"query {number}" for number in range(50)],
        },
    )
    post_project(
        database_client,
        authorization(private_key_pem, PROJECTS_WRITE_SCOPE, company_id=43),
        project_payload
        | {
            "keywords": ["coffee"],
            "grid": {"size": 3, "radius_m": 1000},
        },
    )
    payload = command([catalog])
    location = payload["locations"][0]
    payload["locations"] = [
        location | {"location_id": number} for number in range(101, 109)
    ]

    def start(data, key, company_id=42):
        headers = authorization(
            private_key_pem, RUNS_WRITE_SCOPE, company_id=company_id
        )
        response = submit(database_client, headers, data, key)
        assert response.status_code == 202, response.text
        return response.json()["runs"][0]

    large = start(payload, "bulk")
    assert run_async(plan(large["run_id"]))[0].check_count == 10000

    def checks(receipt, company_id=42):
        headers = authorization(
            private_key_pem, PROJECTS_READ_SCOPE, company_id=company_id
        )
        return get_run(database_client, headers, receipt)

    try:
        with ExitStack() as stack:
            children = [
                stack.enter_context(process(module, tmp_path / f"{name}.log", *args))
                for name, module, args in [
                    ("dispatcher", "tracker.check_delivery.dispatcher", []),
                    ("finalizer", "tracker.projects.runs.finalization", []),
                    (
                        "small",
                        "celery",
                        [
                            "-A",
                            "tracker.check_delivery.celery_app",
                            "worker",
                            "--loglevel=INFO",
                            "-Q",
                            small_queue,
                            "-n",
                            "small@%h",
                        ],
                    ),
                    (
                        "bulk",
                        "celery",
                        [
                            "-A",
                            "tracker.check_delivery.celery_app",
                            "worker",
                            "--loglevel=INFO",
                            "-Q",
                            bulk_queue,
                            "-n",
                            "bulk@%h",
                        ],
                    ),
                ]
            ]
            wait_until(
                lambda: (
                    worker_ready(tmp_path / "small.log")
                    and worker_ready(tmp_path / "bulk.log")
                ),
                *children,
                timeout=WORKER_START_TIMEOUT,
            )
            wait_until(
                lambda: checks(large)["succeeded_check_count"] >= 5,
                *children,
                timeout=45,
            )
            large_before = checks(large)["succeeded_check_count"]
            small = start(payload | {"locations": [location]}, "small", company_id=43)
            assert run_async(plan(small["run_id"]))[0].check_count == 9
            wait_until(
                lambda: checks(small, company_id=43)["status"] == "COMPLETED",
                *children,
                timeout=45,
            )
            large_after = checks(large)
            assert checks(small, company_id=43)["succeeded_check_count"] == 9
            assert large_after["status"] == "RUNNING"
            assert large_before < large_after["succeeded_check_count"] < 10000
    finally:
        delete_test_queues(broker)
