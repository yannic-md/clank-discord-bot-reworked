import asyncio
import logging

import pytest

from core.enums.global_chat import DeliveryStatus, QueuePriority
from features.global_chat.delivery.jobs import (
    BatchResult,
    DeliveryAction,
    JobOutcome,
    PermanentError,
    RateLimitedError,
    TargetGoneError,
    TransientError,
)
from tests.global_chat.queue_support import ScriptedSender, job, make_queue, settle
from tests.shared_support import reread

SENT, FAILED, SKIPPED = DeliveryStatus.SENT, DeliveryStatus.FAILED, DeliveryStatus.SKIPPED


def _explode(*_: object) -> None:
    raise ZeroDivisionError("a bug")


async def test_a_batch_is_delivered_to_every_server_and_reports_every_outcome() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=4)
    queue.start()

    batch = queue.enqueue_batch(1, [job(10), job(20), job(30)])
    result = await asyncio.wait_for(batch.wait(), 1)

    assert isinstance(result, BatchResult)
    assert {guild: outcome.status for guild, outcome in result.outcomes.items()} == {10: SENT, 20: SENT, 30: SENT}
    assert len({outcome.webhook_message_id for outcome in result.outcomes.values()}) == 3
    assert result.first_latency == 0.0
    assert result.last_latency == 0.0
    assert queue.snapshot().pending == 0
    await queue.stop()


async def test_an_empty_batch_is_done_at_once() -> None:
    queue, _ = make_queue(ScriptedSender())

    result = await queue.enqueue_batch(1, []).wait()

    assert result.outcomes == {}
    assert (result.first_latency, result.last_latency) == (None, None)


async def test_starting_a_second_time_changes_nothing() -> None:
    queue, _ = make_queue(ScriptedSender(), workers=2)

    queue.start()
    queue.start()

    assert len(queue._workers) == 2
    await queue.stop()


async def test_the_latency_is_measured_from_the_arrival_of_the_message() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)
    queue.start()

    batch = queue.enqueue_batch(1, [job(10)], received_at=clock.now - 0.25)
    await settle()
    clock.advance(0.5)
    gate.set()
    result = await asyncio.wait_for(batch.wait(), 1)

    assert result.first_latency == pytest.approx(0.75)
    assert result.last_latency == pytest.approx(0.75)
    assert queue.snapshot().first_delivery_p50 == pytest.approx(0.75)
    await queue.stop()


async def test_the_most_important_job_goes_first_and_every_server_keeps_its_own_order() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)

    queue.enqueue_batch(1, [job(10, 1, priority=QueuePriority.SHOWCASE)])
    queue.enqueue_batch(2, [job(20, 2, priority=QueuePriority.USER_MESSAGE)])
    queue.enqueue_batch(3, [job(30, 3, priority=QueuePriority.MODERATION_DELETE, action=DeliveryAction.DELETE)])
    queue.start()
    await settle()

    assert [(entry.guild_id, entry.message_id) for entry in sender.delivered] == [(30, 3), (20, 2), (10, 1)]
    await queue.stop()


async def test_messages_for_one_server_stay_in_the_order_they_arrived_in() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=8)
    queue.start()

    for message_id in range(1, 6):
        queue.enqueue_batch(message_id, [job(10, message_id)])
    await settle()

    assert [entry.message_id for entry in sender.delivered] == [1, 2, 3, 4, 5]
    await queue.stop()


async def test_a_lane_does_one_job_at_a_time_while_other_servers_go_on() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=8)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])
    queue.enqueue_batch(2, [job(10, 2)])
    other = queue.enqueue_batch(3, [job(20, 3)])
    await settle()

    assert (await asyncio.wait_for(other.wait(), 1)).outcomes[20].status is SENT
    assert [entry.message_id for entry in sender.delivered] == [1, 3]  # message 2 waits behind message 1 on server 10

    gate.set()
    await settle()
    assert [entry.message_id for entry in sender.delivered] == [1, 3, 2]
    await queue.stop()


async def test_a_low_priority_gives_way_to_newer_important_jobs_but_not_for_ever() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1)

    queue.enqueue_batch(1, [job(10, 1, priority=QueuePriority.SHOWCASE)])  # delayed by 60 s
    clock.advance(59)
    queue.enqueue_batch(2, [job(20, 2, priority=QueuePriority.USER_MESSAGE)])  # arrives 59 s later, delayed by 0.5 s
    queue.start()
    await settle()
    assert [entry.message_id for entry in sender.delivered] == [2, 1]

    sender.delivered.clear()
    queue.enqueue_batch(3, [job(10, 3, priority=QueuePriority.SHOWCASE)])
    clock.advance(61)  # the showcase waited longer than its delay: a user message that arrives now does not pass it
    queue.enqueue_batch(4, [job(20, 4, priority=QueuePriority.USER_MESSAGE)])
    await settle()
    assert [entry.message_id for entry in sender.delivered] == [3, 4]
    await queue.stop()


async def test_a_delete_cancels_a_send_that_did_not_start_and_nothing_reaches_the_server() -> None:
    sender = ScriptedSender()
    results: list = []
    queue, _ = make_queue(sender, workers=1, results=results)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])  # holds the lane
    waiting = queue.enqueue_batch(2, [job(10, 2)])  # waits in the lane
    deletion = queue.enqueue_batch(2, [job(10, 2, DeliveryAction.DELETE, QueuePriority.MODERATION_DELETE)])
    await settle()

    assert (await deletion.wait()).outcomes[10].reason == "cancelled"
    assert (await waiting.wait()).outcomes[10].status is SKIPPED
    gate.set()
    await settle()
    assert [(entry.message_id, entry.action) for entry in sender.delivered] == [(1, DeliveryAction.SEND)]
    assert [(entry.message_id, outcome.status) for entry, outcome in results if entry.message_id == 2] == [
        (2, SKIPPED),
        (2, SKIPPED),
    ]
    await queue.stop()


async def test_a_send_that_is_on_its_way_to_a_worker_is_cancelled_by_a_delete_too() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1)
    sender.fail(10, 2, RateLimitedError(5))
    queue.start()

    send = queue.enqueue_batch(2, [job(10, 2)])
    await settle()  # a 429: the lane is paused for 5 s and the send is held back by a timer
    deletion = queue.enqueue_batch(2, [job(10, 2, DeliveryAction.DELETE, QueuePriority.MODERATION_DELETE)])
    await settle()

    assert (await deletion.wait()).outcomes[10].reason == "cancelled"
    assert not send.future.done()
    clock.advance(5)
    result = await asyncio.wait_for(send.wait(), 1)
    assert (result.outcomes[10].status, result.outcomes[10].reason) == (SKIPPED, "cancelled")
    assert len(sender.delivered) == 1  # only the try that was answered with the 429
    await queue.stop()


async def test_a_job_that_waits_for_a_worker_is_skipped_when_its_server_leaves() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    gate = sender.hold(20, 1)
    queue.start()

    queue.enqueue_batch(1, [job(20, 1)])  # occupies the only worker
    waiting = queue.enqueue_batch(2, [job(10, 2)])  # is ready, but no worker takes it yet
    await settle()
    queue.forget(10)
    gate.set()
    result = await asyncio.wait_for(waiting.wait(), 1)

    assert (result.outcomes[10].status, result.outcomes[10].reason) == (SKIPPED, "target_gone")
    assert [entry.guild_id for entry in sender.delivered] == [20]
    await queue.stop()


async def test_an_edit_never_overtakes_the_send_of_its_message_even_if_it_is_more_important() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])  # holds the lane
    queue.enqueue_batch(2, [job(10, 2, priority=QueuePriority.SHOWCASE)])
    queue.enqueue_batch(2, [job(10, 2, DeliveryAction.EDIT, QueuePriority.MODERATION_DELETE)])
    await settle()
    gate.set()
    await settle()

    assert [(entry.message_id, entry.action) for entry in sender.delivered] == [
        (1, DeliveryAction.SEND),
        (2, DeliveryAction.SEND),
        (2, DeliveryAction.EDIT),
    ]
    await queue.stop()


async def test_an_edit_waits_for_the_send_of_its_message_and_a_delete_for_a_running_send_too() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=4)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])
    await settle()  # the send is running now
    edit = queue.enqueue_batch(1, [job(10, 1, DeliveryAction.EDIT, QueuePriority.MODERATION_DELETE)])
    deletion = queue.enqueue_batch(1, [job(10, 1, DeliveryAction.DELETE, QueuePriority.MODERATION_DELETE)])
    await settle()
    assert [entry.action for entry in sender.delivered] == [DeliveryAction.SEND]

    gate.set()
    await asyncio.wait_for(deletion.wait(), 1)
    await asyncio.wait_for(edit.wait(), 1)
    assert [entry.action for entry in sender.delivered] == [DeliveryAction.SEND, DeliveryAction.EDIT, DeliveryAction.DELETE]
    await queue.stop()


async def test_an_edit_of_a_message_that_was_delivered_long_ago_runs_at_once() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=2)
    queue.start()

    result = await asyncio.wait_for(queue.enqueue_batch(1, [job(10, 1, DeliveryAction.EDIT)]).wait(), 1)

    assert result.outcomes[10].status is SENT
    assert result.outcomes[10].webhook_message_id is None
    await queue.stop()


async def test_a_429_pauses_the_lane_for_the_time_discord_asked_and_then_tries_again() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=2)
    sender.fail(10, 1, RateLimitedError(3.0))
    queue.start()

    batch = queue.enqueue_batch(1, [job(10, 1)])
    other = queue.enqueue_batch(2, [job(20, 2)])
    await settle()

    assert (await other.wait()).outcomes[20].status is SENT  # the other server is not held up
    assert not batch.future.done()
    queue.enqueue_batch(3, [job(10, 3)])
    clock.advance(2.9)
    await settle()
    assert len([entry for entry in sender.delivered if entry.guild_id == 10]) == 1  # still paused

    clock.advance(0.2)
    result = await asyncio.wait_for(batch.wait(), 1)
    assert result.outcomes[10].status is SENT
    assert result.outcomes[10].attempts == 1  # being told to wait is no failed try
    await queue.stop()


async def test_a_job_that_is_told_to_wait_too_often_is_given_up() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1, max_rate_limit_waits=2)
    sender.fail(10, 1, *[RateLimitedError(1.0)] * 3)
    queue.start()

    batch = queue.enqueue_batch(1, [job(10, 1)])
    for _ in range(3):
        await settle()
        clock.advance(1.0)
    result = await asyncio.wait_for(batch.wait(), 1)

    assert (result.outcomes[10].status, result.outcomes[10].reason) == (FAILED, "rate_limited")
    await queue.stop()


async def test_a_job_that_fails_for_a_passing_reason_is_tried_again_with_growing_pauses() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1, retry_base_seconds=1.0)
    sender.fail(10, 1, TransientError("500"), TransientError("500"))
    queue.start()

    batch = queue.enqueue_batch(1, [job(10, 1)])
    await settle()
    assert len(sender.delivered) == 1
    clock.advance(1.0)  # first pause: 1 s
    await settle()
    assert len(sender.delivered) == 2
    clock.advance(1.9)  # second pause: 2 s
    await settle()
    assert len(sender.delivered) == 2
    clock.advance(0.2)
    result = await asyncio.wait_for(batch.wait(), 1)

    assert (result.outcomes[10].status, result.outcomes[10].attempts) == (SENT, 3)
    await queue.stop()


async def test_the_pause_between_tries_is_capped() -> None:
    queue, _ = make_queue(ScriptedSender(), retry_base_seconds=1.0, retry_max_seconds=5.0)

    assert [queue._backoff(attempts) for attempts in (1, 2, 3, 4, 10)] == [1.0, 2.0, 4.0, 5.0, 5.0]


async def test_a_job_that_keeps_failing_is_given_up_and_an_unexpected_error_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sender = ScriptedSender()
    results: list = []
    queue, clock = make_queue(sender, workers=1, max_attempts=2, results=results)
    sender.fail(10, 1, ValueError("a bug"), TransientError("503"))
    queue.start()

    with caplog.at_level(logging.WARNING, logger="discord"):
        batch = queue.enqueue_batch(1, [job(10, 1)])
        await settle()
        clock.advance(1.0)
        result = await asyncio.wait_for(batch.wait(), 1)

    assert (result.outcomes[10].status, result.outcomes[10].reason, result.outcomes[10].attempts) == (
        FAILED,
        "TransientError",
        2,
    )
    assert "ValueError" in caplog.text
    assert "TransientError" not in caplog.text  # an error the sender raises on purpose is not logged
    assert results[0][1].status is FAILED
    await queue.stop()


async def test_a_missing_webhook_disables_the_server_at_once_and_skips_what_waits_for_it() -> None:
    sender = ScriptedSender()
    results: list = []
    gone: list = []
    queue, _ = make_queue(sender, workers=1, results=results, gone=gone)
    sender.fail(10, 1, TargetGoneError("unknown_webhook", definitive=True))
    gate = sender.hold(10, 1)
    queue.start()

    first = queue.enqueue_batch(1, [job(10, 1)])
    second = queue.enqueue_batch(2, [job(10, 2)])
    await settle()
    gate.set()
    await settle()

    assert (await first.wait()).outcomes[10].status is FAILED
    assert (await second.wait()).outcomes[10].reason == "target_gone"
    assert gone == [(10, "unknown_webhook")]
    later = queue.enqueue_batch(3, [job(10, 3)])  # nothing is sent to a disabled server
    assert (await later.wait()).outcomes[10].status is SKIPPED
    assert [entry.message_id for entry in sender.delivered] == [1]
    await queue.stop()


async def test_a_forbidden_webhook_disables_the_server_only_after_several_in_a_row() -> None:
    sender = ScriptedSender()
    gone: list = []
    queue, _ = make_queue(sender, workers=1, forbidden_strikes=3, gone=gone)
    sender.fail(10, 1, TargetGoneError("forbidden", definitive=False))
    sender.fail(10, 2, TargetGoneError("forbidden", definitive=False))
    sender.fail(10, 3, TargetGoneError("forbidden", definitive=False))
    queue.start()

    for message_id in (1, 2):
        await queue.enqueue_batch(message_id, [job(10, message_id)]).wait()
    assert gone == []

    await queue.enqueue_batch(3, [job(10, 3)]).wait()
    assert gone == [(10, "forbidden")]
    await queue.stop()


async def test_a_success_between_two_forbidden_answers_resets_the_count() -> None:
    sender = ScriptedSender()
    gone: list = []
    queue, _ = make_queue(sender, workers=1, forbidden_strikes=2, gone=gone)
    sender.fail(10, 1, TargetGoneError("forbidden", definitive=False))
    sender.fail(10, 3, TargetGoneError("forbidden", definitive=False))
    queue.start()

    for message_id in (1, 2, 3):
        await queue.enqueue_batch(message_id, [job(10, message_id)]).wait()

    assert gone == []
    await queue.stop()


async def test_a_disabled_server_is_sent_to_again_once_it_is_revived() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    sender.fail(10, 1, TargetGoneError("unknown_webhook", definitive=True))
    queue.start()
    await queue.enqueue_batch(1, [job(10, 1)]).wait()

    queue.revive(10)
    queue.revive(999)  # a server the queue does not know
    result = await asyncio.wait_for(queue.enqueue_batch(2, [job(10, 2)]).wait(), 1)

    assert result.outcomes[10].status is SENT
    await queue.stop()


async def test_a_failing_hook_does_not_stop_the_queue(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    monkeypatch.setattr(queue, "_on_result", _explode)
    monkeypatch.setattr(queue, "_on_target_gone", _explode)
    sender.fail(10, 1, TargetGoneError("unknown_webhook", definitive=True))
    queue.start()

    with caplog.at_level(logging.ERROR, logger="discord"):
        first = await queue.enqueue_batch(1, [job(10, 1)]).wait()
        second = await queue.enqueue_batch(2, [job(20, 2)]).wait()

    assert first.outcomes[10].status is FAILED
    assert second.outcomes[20].status is SENT
    assert "could not store the result" in caplog.text
    assert "could not handle the loss" in caplog.text
    await queue.stop()


async def test_a_server_that_left_is_forgotten_and_its_waiting_jobs_are_skipped() -> None:
    sender = ScriptedSender()
    gone: list = []
    queue, _ = make_queue(sender, workers=1, gone=gone)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])
    waiting = queue.enqueue_batch(2, [job(10, 2)])
    await settle()
    queue.forget(10)  # the lane is busy: it stays, but dead
    queue.forget(777)  # unknown: nothing happens
    gate.set()
    await settle()

    assert (await waiting.wait()).outcomes[10].reason == "target_gone"
    assert gone == []  # the server asked for it, nobody needs to be told
    queue.forget(10)  # idle now: the lane is dropped
    assert 10 not in queue._lanes
    await queue.stop()


async def test_a_bug_in_the_queue_fails_the_job_but_keeps_the_worker_alive(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    monkeypatch.setattr(queue, "_backoff", _explode)
    sender.fail(10, 1, TransientError("503"))
    queue.start()

    with caplog.at_level(logging.ERROR, logger="discord"):
        broken = await asyncio.wait_for(queue.enqueue_batch(1, [job(10, 1)]).wait(), 1)
        monkeypatch.undo()
        fine = await asyncio.wait_for(queue.enqueue_batch(2, [job(10, 2)]).wait(), 1)

    assert (broken.outcomes[10].status, broken.outcomes[10].reason) == (FAILED, "crashed")
    assert fine.outcomes[10].status is SENT
    assert "crashed" in caplog.text
    await queue.stop()


async def test_a_job_is_only_finished_once() -> None:
    results: list = []
    queue, _ = make_queue(ScriptedSender(), workers=1, results=results)
    batch = queue.enqueue_batch(1, [job(10, 1)])  # not started: the job waits in the queue of the workers
    entry = queue._ready.get_nowait()[2]

    queue._finish(entry, JobOutcome(SENT))
    queue._finish(entry, JobOutcome(FAILED))

    assert [outcome.status for _, outcome in results] == [SENT]
    assert batch.remaining == 0


async def test_stopping_cancels_the_batches_that_are_not_done() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=2)
    sender.hold(10, 1)
    sender.fail(20, 2, RateLimitedError(60))
    queue.start()

    batch = queue.enqueue_batch(1, [job(10, 1)])  # running, held by its gate
    limited = queue.enqueue_batch(2, [job(20, 2)])
    await settle()
    queue.enqueue_batch(3, [job(20, 3)])  # reserved by the paused lane of server 20, held by a timer
    await settle()
    assert [timer.cancelled for _, _, timer in clock.timers] == [False]
    await queue.stop()

    assert batch.future.cancelled()
    assert limited.future.cancelled()
    assert [timer.cancelled for _, _, timer in clock.timers] == [True]  # the pause of the lane was stopped too
    assert queue._workers == []
    assert queue._batches == set()
    with pytest.raises(asyncio.CancelledError):
        await batch.wait()


async def test_the_progress_of_a_message_is_known_while_it_is_in_the_queue() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=2)
    gate = sender.hold(10, 1)
    queue.start()

    batch = queue.enqueue_batch(1, [job(10, 1), job(20, 1)])
    await settle()
    assert queue.progress_of(1) == (1, 2)
    assert queue.progress_of(99) is None

    gate.set()
    await batch.wait()
    assert queue.progress_of(1) is None
    await queue.stop()


async def test_the_queue_is_saturated_by_too_many_jobs_or_too_long_a_wait() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1, max_pending=3, max_eta_seconds=10.0)

    empty = queue.saturated
    queue.enqueue_batch(1, [job(10, 1), job(20, 1), job(30, 1)])
    full = queue.saturated  # three are pending
    assert (empty, full) == (False, True)

    roomy, clock = make_queue(sender, workers=1, max_pending=1000, max_eta_seconds=10.0)
    roomy.metrics.added(QueuePriority.USER_MESSAGE)
    no_estimate = roomy.saturated  # nothing was processed yet, so there is no estimate

    for _ in range(10):  # 10 deliveries in 1 s => 10 per second
        roomy.metrics.added(QueuePriority.USER_MESSAGE)
        roomy.metrics.finished(QueuePriority.USER_MESSAGE, delivered=True)
    for _ in range(200):
        roomy.metrics.added(QueuePriority.USER_MESSAGE)
    too_slow = roomy.saturated  # 201 pending at 10 per second takes 20 s
    assert (no_estimate, too_slow) == (False, True)
    clock.advance(0)


async def test_the_real_event_loop_timer_is_used_by_default() -> None:
    from features.global_chat.delivery.engine import DeliveryQueue

    sender = ScriptedSender()
    queue = DeliveryQueue(sender)
    timer = queue._call_later(60, lambda: None)

    timer.cancel()
    assert queue.settings.workers > 0


async def test_a_fresh_queue_has_no_numbers_to_tell() -> None:
    queue, _ = make_queue(ScriptedSender())

    snapshot = queue.snapshot()

    assert snapshot.pending == 0
    assert snapshot.throughput == 0.0
    assert snapshot.eta_seconds is None
    assert (snapshot.first_delivery_p50, snapshot.last_delivery_p95) == (None, None)
    assert all(count == 0 for count in snapshot.pending_by_priority.values())


async def test_the_throughput_only_counts_the_last_window_and_the_percentiles_come_from_the_samples() -> None:
    queue, clock = make_queue(ScriptedSender())
    metrics = queue.metrics

    for _ in range(10):
        metrics.added(QueuePriority.USER_MESSAGE)
        metrics.finished(QueuePriority.USER_MESSAGE, delivered=True)
    metrics.added(QueuePriority.EVENT)
    metrics.finished(QueuePriority.EVENT, delivered=False)  # a failed delivery is no throughput
    clock.advance(2)
    assert metrics.throughput() == pytest.approx(5.0)  # 10 deliveries in 2 s
    metrics.added(QueuePriority.SHOWCASE)
    assert queue.snapshot().pending_by_priority[QueuePriority.SHOWCASE] == 1
    assert metrics.eta_seconds() == pytest.approx(0.2)

    clock.advance(60)  # all of them are older than the window now
    assert metrics.throughput() == 0.0

    for latency in range(1, 101):
        metrics.message_done(latency / 100, latency / 10)
    metrics.message_done(None, None)
    snapshot = metrics.snapshot()
    assert (snapshot.first_delivery_p50, snapshot.first_delivery_p95) == (0.51, 0.96)
    assert (snapshot.last_delivery_p50, snapshot.last_delivery_p95) == (5.1, 9.6)


async def test_a_message_that_discord_refuses_fails_at_once_without_another_try() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    sender.fail(10, 1, PermanentError("http_400_50035"))
    queue.start()

    result = await asyncio.wait_for(queue.enqueue_batch(1, [job(10, 1)]).wait(), 1)

    assert (result.outcomes[10].status, result.outcomes[10].reason) == (FAILED, "http_400_50035")
    assert len(sender.delivered) == 1
    await queue.stop()


async def test_the_servers_with_an_unfinished_copy_are_known_and_unstarted_copies_can_be_taken_back() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1), job(20, 1), job(30, 1)])
    queue.enqueue_batch(2, [job(10, 2)])
    await settle()

    assert queue.unfinished_send_guilds(1) == {10, 20, 30}  # one is running, two wait for the only worker
    assert queue.unfinished_send_guilds(99) == set()
    assert queue.unfinished_send_payload(1, 20) == job(20, 1).payload
    assert queue.unfinished_send_payload(99, 20) is None  # nothing of this message is on its way
    assert queue.unfinished_send_payload(1, 99) is None  # nothing is on its way to that server
    assert queue.cancel_unsent(1) == 2  # the running copy cannot be taken back
    assert queue.cancel_unsent(1) == 0  # nothing is left to cancel
    assert queue.unfinished_send_guilds(1) == {10}
    assert queue.unfinished_send_payload(1, 20) is None  # it was taken back

    gate.set()
    await settle()
    assert [(entry.guild_id, entry.message_id) for entry in sender.delivered] == [(10, 1), (10, 2)]
    await queue.stop()


#
#                                       MESSAGES AND THEIR PLACE IN THE LINE
#


async def test_a_message_is_one_whatever_number_of_deliveries_it_makes() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)  # (nothing gets through: the one worker waits)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1), job(20, 1), job(30, 1)])
    queue.enqueue_batch(2, [job(10, 2), job(20, 2)])
    await settle()

    assert queue.snapshot().pending == 5  # five deliveries ...
    assert queue.pending_messages == 2  # ... of two messages

    gate.set()
    await settle()
    assert reread(queue).pending_messages == 0
    await queue.stop()


async def test_an_edit_or_a_delete_is_no_message_that_waits() -> None:
    sender = ScriptedSender()
    queue, _ = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])
    queue.enqueue_batch(2, [job(10, 2, DeliveryAction.DELETE, QueuePriority.OWN_EDIT_DELETE)])
    await settle()

    assert queue.pending_messages == 1
    assert queue.position_of(1) == 1
    assert queue.position_of(2) is None  # (a delete has no place in the line of the messages)
    gate.set()
    await settle()
    await queue.stop()


async def test_the_place_of_a_message_is_its_turn_among_the_messages_that_arrived_before_it() -> None:
    sender = ScriptedSender()
    queue, clock = make_queue(sender, workers=1)
    gate = sender.hold(10, 1)
    queue.start()

    queue.enqueue_batch(1, [job(10, 1)])
    clock.advance(1)
    queue.enqueue_batch(2, [job(10, 2)])
    clock.advance(1)
    queue.enqueue_batch(3, [job(10, 3)])
    queue.enqueue_batch(4, [job(10, 4)])  # (the same moment as 3: the older ID goes first)
    await settle()

    assert [queue.position_of(message_id) for message_id in (1, 2, 3, 4)] == [1, 2, 3, 4]
    assert queue.position_of(99) is None  # (not in the queue)

    gate.set()
    await settle()
    assert queue.position_of(1) is None  # (done: no place any more)
    await queue.stop()
