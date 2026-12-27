from pathlib import Path
import pytest
import signal
import subprocess
import time
from typing import Any, TypedDict


class EngineContext(TypedDict):
    logger: subprocess.Popen[Any]
    ingest: subprocess.Popen[Any]
    input_file: Path
    output_file: Path


def wait_for_condition(
    predicate: Any,
    engine: EngineContext,
    timeout: float = 15.0,
    poll_interval: float = 0.2,
) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert engine["ingest"].poll() is None, "log_processor_daemon exited early"
        assert engine["logger"].poll() is None, "log_sink_daemon exited early"

        result = predicate()
        if result:
            return result
        time.sleep(poll_interval)

    return predicate()


@pytest.mark.timeout(30)
def test_high_volume_burst_no_drops_or_deadlocks(engine: EngineContext) -> None:
    """Flood the pipeline with 10,000 lines to saturate both queues."""
    batch = []
    expected_errors = []

    for i in range(5000):
        batch.append(f"2026-12-26 12:00:00 [INFO] Heartbeat {i}")
        error_line = f"2026-12-26 12:00:00 [ERROR] Stress load {i}"
        batch.append(error_line)
        expected_errors.append(error_line)

    # Write all 10,000 lines in one burst so queues stay saturated under backpressure
    with engine["input_file"].open("a", encoding="utf-8") as f:
        f.write("\n".join(batch) + "\n")
        f.flush()

    output_file = engine["output_file"]

    def read_all_lines():
        if not output_file.exists():
            return []
        lines = output_file.read_text(encoding="utf-8").splitlines()
        return lines if len(lines) >= len(expected_errors) else []

    received_lines = wait_for_condition(read_all_lines, engine, timeout=20.0)

    # On timeout, grab whatever actually landed in output.log
    if not received_lines and output_file.exists():
        received_lines = output_file.read_text(encoding="utf-8").splitlines()

    assert len(received_lines) == len(expected_errors)
    assert sorted(received_lines) == sorted(expected_errors)


@pytest.mark.timeout(15)
def test_sigterm_under_active_load(engine: EngineContext) -> None:
    """Verify both daemons shut down cleanly on SIGTERM while actively processing logs."""
    burst = [
        f"2026-12-26 12:01:00 [ERROR] Mid-processing shutdown stress line {i}"
        for i in range(3000)
    ]

    with engine["input_file"].open("a", encoding="utf-8") as f:
        f.write("\n".join(burst) + "\n")
        f.flush()

    output_file = engine["output_file"]

    def processing_started():
        return output_file.exists() and output_file.stat().st_size > 0

    assert wait_for_condition(
        processing_started, engine, timeout=5.0, poll_interval=0.01
    ), "Pipeline never started writing output before SIGTERM"

    engine["ingest"].send_signal(signal.SIGTERM)
    engine["logger"].send_signal(signal.SIGTERM)

    assert engine["ingest"].wait(timeout=5) == 0
    assert engine["logger"].wait(timeout=5) == 0


@pytest.mark.timeout(15)
def test_oversized_log_line_does_not_crash_pipeline(engine: EngineContext) -> None:
    """Verify an oversized log line does not crash the daemons or block later logs."""
    oversized_line = "2026-12-26 12:02:00 [ERROR] " + ("X" * 16384)
    normal_line = "2026-12-26 12:02:01 [ERROR] Normal line after oversized payload"

    with engine["input_file"].open("a", encoding="utf-8") as f:
        f.write(oversized_line + "\n")
        f.write(normal_line + "\n")
        f.flush()

    output_file = engine["output_file"]

    def normal_line_arrived():
        if not output_file.exists():
            return False
        lines = output_file.read_text(encoding="utf-8", errors="replace").splitlines()
        return normal_line in lines

    assert wait_for_condition(
        normal_line_arrived, engine, timeout=5.0
    ), "Normal line never arrived after oversized input"
