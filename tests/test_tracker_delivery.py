import asyncio
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import httpx2
import pytest
from alembic import command as migrations
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.core.db import database_url
from apps.tracker.src.tracker.jobs import planner
from apps.tracker.src.tracker.jobs.dispatcher import dispatch_one
from apps.tracker.src.tracker.jobs.execution import (
    execute_delivery,
    prepare_check,
    save_observation,
)
from apps.tracker.src.tracker.jobs.provider import FakeProvider, TemporaryProviderError
from apps.tracker_contract import PROJECTS_READ_SCOPE, RUNS_WRITE_SCOPE

from .test_tracker_execution import RecordingProvider, get_check, persisted_check
from .test_tracker_projects import authorization, post_project
from .test_tracker_provider import FIXTURE, OBSERVED_AT
from .test_tracker_runs import command, get_run, plan, query, run_async, submit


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


def test_automatic_planner_skips_failed_run_then_retries_alongside_cli(
    schema,
    database_client,
    accepted,
    monkeypatch,
):
    headers, payload, first = accepted
    second = submit(database_client, headers, payload, "second").json()["runs"][0]
    plan_one = planner.plan_run

    async def fail_one(session, run_id):
        if run_id == UUID(first["run_id"]):
            raise SQLAlchemyError("simulated planning error")
        return await plan_one(session, run_id)

    async def poll():
        engine = create_async_engine(database_url(), hide_parameters=True)
        sessions = async_sessionmaker(engine)
        try:
            with monkeypatch.context() as patch:
                patch.setattr(planner, "plan_run", fail_one)
                cursor = await planner.plan_pending_page(sessions, limit=1)
                assert cursor[1] == UUID(first["run_id"])
                await planner.plan_pending_page(sessions, cursor, limit=1)
            await asyncio.gather(
                planner.plan_pending_page(sessions), plan(first["run_id"])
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


def test_dispatch_republishes_same_attempt_after_lost_confirmation(schema, planned):
    sent = []

    def record_publish(check_id, attempt_no):
        assert not session.in_transaction()
        sent.append((check_id, attempt_no))

    def fail_before_confirm(check_id, attempt_no):
        record_publish(check_id, attempt_no)
        raise ConnectionError("confirmation lost")

    with Session(schema[1]) as session:
        with pytest.raises(ConnectionError):
            dispatch_one(session, fail_before_confirm)
        assert publication_time(schema, planned) is None
        assert dispatch_one(session, record_publish)
        assert publication_time(schema, planned) is not None
        assert not dispatch_one(session, record_publish)
    assert sent == [(planned, 1), (planned, 1)]
    assert persisted_check(schema, planned).status == "PENDING"


def test_dispatch_skips_superseded_and_completed_commands(schema, planned):
    with Session(schema[1]) as session:
        query(schema, "UPDATE check_jobs SET attempt_no = 2 WHERE id = :id", {"id": planned})
        assert not dispatch_one(session, lambda *_: pytest.fail("stale command"))
        query(schema, "UPDATE check_jobs SET attempt_no = 1 WHERE id = :id", {"id": planned})
        execute_delivery(session, planned, 1, FakeProvider())
        assert not dispatch_one(session, lambda *_: pytest.fail("completed check"))
    assert publication_time(schema, planned) is None


def test_early_and_concurrent_delivery_preserve_one_observation(schema, planned):
    engine = schema[1]
    started, finish = Event(), Event()

    def worker():
        with Session(engine) as session:

            def block_search():
                assert not session.in_transaction()
                started.set()
                assert finish.wait(8)

            execute_delivery(
                session,
                planned,
                1,
                RecordingProvider(
                    FakeProvider(),
                    before_search=block_search,
                ),
            )

    with Session(engine) as session, ThreadPoolExecutor(max_workers=1) as pool:
        def publish(check_id, attempt_no):
            future = pool.submit(worker)
            duplicate = RecordingProvider(FakeProvider(clock=lambda: OBSERVED_AT))
            try:
                assert started.wait(8)
                assert publication_time(schema, planned) is None
                assert persisted_check(schema, planned).status == "PENDING"
                with Session(engine) as delivery_session:
                    execute_delivery(delivery_session, check_id, attempt_no, duplicate)
                assert len(duplicate.requests) == 1
            finally:
                finish.set()
            future.result(timeout=8)

        assert dispatch_one(session, publish)
        assert publication_time(schema, planned) is not None
        replay = RecordingProvider(FakeProvider())
        execute_delivery(session, planned, 1, replay)
        assert not replay.requests
    row = persisted_check(schema, planned)
    assert (row.status, row.rank, row.observed_at) == ("SUCCEEDED", 2, OBSERVED_AT)


def test_delivery_failure_keeps_job_pending_for_manual_redelivery(schema, planned):
    with Session(schema[1]) as session:
        assert dispatch_one(session, lambda *_: None)
        failing = FakeProvider(temporary_failure_case=FIXTURE["cases"][0]["id"])
        with pytest.raises(TemporaryProviderError):
            execute_delivery(session, planned, 1, failing)
        assert persisted_check(schema, planned).status == "PENDING"
        assert persisted_check(schema, planned).check_id is None
        execute_delivery(session, planned, 1, FakeProvider())
    assert persisted_check(schema, planned).status == "SUCCEEDED"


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
        assert dispatch_one(session, lambda *_: None)
        with pytest.raises(SQLAlchemyError, match="simulated delivery commit failure"):
            execute_delivery(session, planned, 1, FakeProvider())
        assert persisted_check(schema, planned).status == "PENDING"
        assert persisted_check(schema, planned).check_id is None
        query(schema, "DROP TRIGGER fail_delivery_commit ON position_observations")
        execute_delivery(session, planned, 1, FakeProvider())
    assert persisted_check(schema, planned).status == "SUCCEEDED"


def test_stale_attempt_cannot_call_provider_or_commit_observation(schema, planned):
    provider = RecordingProvider(FakeProvider())
    with Session(schema[1]) as session:
        prepared = prepare_check(session, planned, attempt_no=1)
        query(schema, "UPDATE check_jobs SET attempt_no = 2 WHERE id = :id", {"id": planned})
        execute_delivery(session, planned, 1, provider)
        assert not provider.requests
        assert save_observation(session, planned, prepared, FakeProvider().search(prepared.request)) is None
    assert persisted_check(schema, planned).status == "PENDING"
    assert persisted_check(schema, planned).check_id is None


def test_delivery_migration_preserves_observations_and_rebuilds_unfinished_commands(
    schema, planned
):
    _, engine, config = schema
    with Session(engine) as session:
        assert dispatch_one(session, lambda *_: None)
        execute_delivery(session, planned, 1, FakeProvider(clock=lambda: OBSERVED_AT))

    before = persisted_check(schema, planned)
    jobs = query(schema, "SELECT id, run_id FROM check_jobs ORDER BY id")
    runs = query(schema, "SELECT id, status, started_at FROM tracking_runs ORDER BY id")
    migrations.downgrade(config, "0007")
    assert not inspect(engine).has_table("requested_jobs")
    pending = query(schema, "SELECT id FROM check_jobs WHERE status = 'PENDING' ORDER BY id")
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
        query(schema, f"UPDATE check_jobs SET {transition} WHERE id = :id", {"id": row.id})

    for _ in range(2):
        migrations.upgrade(config, "head")
        migrations.check(config)
        assert persisted_check(schema, planned) == before
        assert query(schema, "SELECT id, run_id FROM check_jobs ORDER BY id") == jobs
        assert query(schema, "SELECT id, status, started_at FROM tracking_runs ORDER BY id") == runs
        assert query(
            schema, "SELECT id FROM check_jobs WHERE status = 'PENDING' ORDER BY id"
        ) == pending
        commands = query(
            schema, "SELECT check_id, attempt_no, published_at FROM requested_jobs ORDER BY check_id"
        )
        assert [(row.check_id, row.attempt_no, row.published_at) for row in commands] == [
            (row.id, 1, None) for row in pending
        ]
        migrations.downgrade(config, "0007")
        assert not inspect(engine).has_table("requested_jobs")
    migrations.upgrade(config, "head")


@contextmanager
def process(module, log_path, *args):
    env = os.environ | {"PYTHONPATH": str(Path("apps/tracker/src").resolve())}
    with log_path.open("w", encoding="utf-8") as log_file:
        child = subprocess.Popen(
            [sys.executable, "-m", module, *args],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=4)


def wait_until(predicate, *children, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert all(child.poll() is None for child in children), (
            "A background process exited"
        )
        if predicate():
            return
        time.sleep(0.1)
    pytest.fail("Background work did not reach the expected state")


@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1",
    reason="requires RabbitMQ and Linux prefork",
)
def test_post_to_real_celery_worker_without_manual_planning(
    schema,
    tracker_over_http,
    project_payload,
    monkeypatch,
    request,
    tmp_path,
):
    from kombu.connection import Connection
    from kombu.entity import Queue
    from kombu.exceptions import OperationalError

    queue = f"tracking.test.{uuid4().hex}"
    monkeypatch.setenv("TRACKER_CHECK_QUEUE", queue)
    from apps.tracker.src.tracker.jobs.celery_app import (
        TASK_NAME,
        CheckPublisher,
        PublishReturned,
        app,
    )

    worker_log = tmp_path / "worker.log"
    with app.connection_for_write() as connection:
        with pytest.raises(PublishReturned):
            CheckPublisher(connection).producer.publish(
                {}, routing_key=f"{queue}.unbound", mandatory=True, confirm_timeout=5
            )
    try:
        with httpx2.Client(
            base_url=tracker_over_http, timeout=5, trust_env=False
        ) as client:
            headers, _, receipt = accept_run(
                client,
                request.getfixturevalue("project_headers"),
                project_payload,
                request.getfixturevalue("private_key_pem"),
            )
            assert receipt["status"] == "PENDING"
            initial = get_run(client, headers, receipt)
            assert (initial["check_count"], initial["succeeded_check_count"]) == (0, 0)

            run_id = receipt["run_id"]
            with process(
                "tracker.jobs.planner", tmp_path / "planner.log"
            ) as planner_proc:
                wait_until(
                    lambda: get_run(client, headers, receipt)["check_count"] == 50,
                    planner_proc,
                )

            with socket.socket() as unavailable, Session(schema[1]) as session:
                unavailable.bind(("127.0.0.1", 0))
                with Connection(
                    hostname="127.0.0.1",
                    port=unavailable.getsockname()[1],
                    transport="pyamqp",
                    connect_timeout=1,
                ) as offline:
                    with pytest.raises((OSError, OperationalError)):
                        dispatch_one(session, CheckPublisher(offline))
                assert not query(
                    schema, "SELECT check_id FROM requested_jobs WHERE published_at IS NOT NULL"
                )

            # The broker confirmed this publication, but the dispatcher never marked the outbox.
            first = query(schema, "SELECT check_id, attempt_no FROM requested_jobs LIMIT 1")[0]
            with app.connection_for_write() as connection:
                CheckPublisher(connection)(first.check_id, first.attempt_no)
            assert publication_time(schema, first.check_id) is None

            with process(
                "tracker.jobs.dispatcher", tmp_path / "dispatcher.log"
            ) as dispatcher:
                wait_until(
                    lambda: (
                        query(
                            schema,
                            "SELECT count(*) AS n FROM requested_jobs WHERE published_at IS NOT NULL",
                        )[0].n
                        == 50
                    ),
                    dispatcher,
                )
                with app.connection_for_read() as connection:
                    ready = Queue(queue)(connection.default_channel).queue_declare(
                        passive=True
                    )
                    assert ready.message_count == 51
                planned_report = get_run(client, headers, receipt)
                assert (
                    planned_report["check_count"],
                    planned_report["succeeded_check_count"],
                ) == (50, 0)

                with process(
                    "celery",
                    worker_log,
                    "-A",
                    "tracker.jobs.celery_app",
                    "worker",
                    "--loglevel=INFO",
                    "--hostname",
                    f"{queue}@%h",
                ) as worker:
                    wait_until(
                        lambda: (
                            get_run(client, headers, receipt)["succeeded_check_count"]
                            == 50
                        ),
                        dispatcher,
                        worker,
                    )
                    assert (
                        query(
                            schema, "SELECT count(*) AS n FROM position_observations"
                        )[0].n
                        == 50
                    )
                    example = get_check(schema, run_id, FIXTURE["cases"][0]).id
                    before = persisted_check(schema, example)
                    with app.connection_for_write() as connection:
                        publisher = CheckPublisher(connection)
                        for check_id, attempt_no in [
                            (str(example), 1),
                            (str(example), 2),
                            ("bad-id", 1),
                            (str(uuid4()), 1),
                            (str(example), True),
                        ]:
                            task_id = app.send_task(
                                TASK_NAME,
                                args=[check_id, attempt_no],
                                producer=publisher.producer,
                                mandatory=True,
                                timeout=5,
                                confirm_timeout=5,
                            ).id
                            wait_until(
                                lambda: (
                                    f"Task {TASK_NAME}[{task_id}] succeeded"
                                    in worker_log.read_text(encoding="utf-8")
                                ),
                                worker,
                            )
                    assert persisted_check(schema, example) == before
                    assert (
                        get_run(client, headers, receipt)["succeeded_check_count"] == 50
                    )
                    assert (
                        query(
                            schema, "SELECT count(*) AS n FROM position_observations"
                        )[0].n
                        == 50
                    )
    finally:
        with app.connection_for_write() as connection:
            Queue(queue)(connection.default_channel).delete()
