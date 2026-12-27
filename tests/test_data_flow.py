from pathlib import Path
import subprocess
import time
from typing import Any, TypedDict


class EngineContext(TypedDict):
    logger: subprocess.Popen[Any]
    ingest: subprocess.Popen[Any]
    input_file: Path
    output_file: Path


def append_lines(input_file: Path, lines: list[str]) -> None:
    """Append newline-terminated log lines to the targeted input file."""

    with input_file.open("a", encoding="utf-8") as f:
        f.writelines(f"{line}\n" for line in lines)


def wait_for_lines(
    output_file: Path, expected_count: int, timeout: float = 3.0
) -> list[str]:
    """Poll output_file until expected_count lines are written or timeout expires"""

    deadline = time.monotonic() + timeout
    lines = []

    while time.monotonic() < deadline:
        if output_file.exists():
            lines = output_file.read_text(encoding="utf-8").splitlines()
            if len(lines) >= expected_count:
                return lines
        time.sleep(0.05)

    return lines


def assert_daemons_running(engine: EngineContext) -> None:
    assert engine["ingest"].poll() is None, "log_processor_daemon exited unexpectedly"
    assert engine["logger"].poll() is None, "log_sink_daemon exited unexpectedly"


def test_severity_filtering(engine: EngineContext):
    ignored_lines = [
        "2026-11-29 12:00:01 [INFO] Routine heartbeat check",
        "2026-11-29 12:00:02 Untagged diagnostic message",
    ]
    expected_lines = [
        "2026-11-29 12:00:03 [WARNING] Disk usage above 85%",
        "2026-11-29 12:00:04 [ERROR] Sensor timeout on bus 1",
        "2026-11-29 12:00:05 [CRITICAL] Emergency thermal shutdown triggered",
    ]

    append_lines(engine["input_file"], ignored_lines + expected_lines)

    received_lines = wait_for_lines(
        engine["output_file"], expected_count=len(expected_lines)
    )

    assert_daemons_running(engine)
    assert len(received_lines) == len(expected_lines)
    assert set(received_lines) == set(expected_lines)


def test_live_tailing_across_multiple_appends(engine: EngineContext) -> None:
    first_line = "2026-11-29 12:01:01 [ERROR] Initial connection lost"
    second_line = "2026-11-29 12:01:05 [CRITICAL] Failover node unreachable"

    append_lines(engine["input_file"], lines=[first_line])
    first_snapshot = wait_for_lines(engine["output_file"], expected_count=1)
    assert first_snapshot == [first_line]

    append_lines(engine["input_file"], lines=[second_line])
    second_snapshot = wait_for_lines(engine["output_file"], expected_count=2)

    assert_daemons_running(engine)
    assert second_snapshot == [first_line, second_line]


def test_batch_completeness_no_drops(engine: EngineContext) -> None:
    batch = []
    expected_errors = []

    for i in range(50):
        batch.append(f"2026-11-29 12:02:00 [INFO] Normal telemetry packet {i}")
        error_line = f"2026-11-29 12:02:00 [ERROR] Checksum mismatch msg_{i}"
        batch.append(error_line)
        expected_errors.append(error_line)

    append_lines(engine["input_file"], batch)
    received_lines = wait_for_lines(
        engine["output_file"], expected_count=len(expected_errors), timeout=5.0
    )

    assert_daemons_running(engine)
    assert len(received_lines) == len(expected_errors)
    assert set(received_lines) == set(expected_errors)


def test_unmatched_logs_produce_empty_output(engine: EngineContext) -> None:
    ignored_batch = [
        f"2026-11-29 12:03:00 [INFO] Heartbeat tick {i}" for i in range(5)
    ] + [f"2026-11-29 12:03:01 [DEBUG] Trace frame {i}" for i in range(5)]

    append_lines(engine["input_file"], ignored_batch)

    # Wait after LogReader's 1-second EOF retry interval to confirm nothing is written
    time.sleep(1.2)

    assert_daemons_running(engine)
    output_file = engine["output_file"]
    contents = output_file.read_text(encoding="utf-8") if output_file.exists() else ""

    assert contents == ""


def test_partial_line_reassembly(engine: EngineContext) -> None:
    part_1 = "2026-11-29 12:04:00 [ERR"
    part_2 = "OR] Split across two writes"

    with engine["input_file"].open("a", encoding="utf-8") as f:
        f.write(part_1)
        f.flush()

    # Wait for LogReader to wake up, read part_1, and hit EOF before '\n'
    time.sleep(1.2)
    output_file = engine["output_file"]
    contents = output_file.read_text(encoding="utf-8") if output_file.exists() else ""
    assert contents == "", "Incomplete line should not be flushed before newline"

    # Finish the line with '\n'
    with engine["input_file"].open("a", encoding="utf-8") as f:
        f.write(f"{part_2}\n")
        f.flush()

    received_line = wait_for_lines(output_file, expected_count=1)
    assert_daemons_running(engine)
    assert received_line == [part_1 + part_2]
