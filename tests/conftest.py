from pathlib import Path
import pytest
import subprocess
import signal
import time
import os

REPO_ROOT = Path(__file__).resolve().parent.parent


def get_build_dir():
    raw = os.environ.get("BUILD_DIR", "build")
    path = Path(raw)
    return path if path.is_absolute() else REPO_ROOT / path


@pytest.fixture
def engine(tmp_path):
    build_dir = get_build_dir()
    logger_bin = build_dir / "log_sink_daemon"
    ingest_bin = build_dir / "log_processor_daemon"

    assert logger_bin.is_file(), f"Missing binary: {logger_bin}"
    assert ingest_bin.is_file(), f"Missing binary: {ingest_bin}"

    input_file = tmp_path / "input.txt"
    input_file.touch()  # Ensure LogReader can open the file
    output_file = tmp_path / "output.log"

    # Save stderr to files for teardown sanitizer checks.
    # Avoids deadlocking if daemon output fills a 64 KB subprocess.PIPE buffer.
    logger_err = tmp_path / "logger.stderr"
    ingest_err = tmp_path / "ingest.stderr"

    with logger_err.open("wb") as err:
        logger = subprocess.Popen(
            [str(logger_bin), "--output", str(output_file)], stderr=err
        )
    time.sleep(0.3)  # Wait for startup to finish

    with ingest_err.open("wb") as err:
        ingest = subprocess.Popen(
            [str(ingest_bin), "--input", str(input_file)], stderr=err
        )
    time.sleep(0.3)  # Wait for startup to finish

    yield {
        "logger": logger,
        "ingest": ingest,
        "input_file": input_file,
        "output_file": output_file,
    }

    # Signal both daemons in parallel, wait for exit, and fail on unclean shutdowns or sanitizer reports.
    processes = (("ingest", ingest, ingest_err), ("logger", logger, logger_err))

    for _, p, _ in processes:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)

    errors = []
    for name, p, err_path in processes:
        try:
            return_code = p.wait(timeout=5)
            if return_code != 0:
                stderr_text = err_path.read_text(encoding="utf-8", errors="replace").strip()
                errors.append(
                    f"{name} (pid={p.pid}) exited with code {return_code}\n{stderr_text}"
                )
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            stderr_text = err_path.read_text(encoding="utf-8", errors="replace").strip()
            errors.append(
                f"{name} (pid={p.pid}) failed to shut down gracefully on SIGTERM\n{stderr_text}"
            )

    if errors:
        pytest.fail("\n\n".join(errors))
