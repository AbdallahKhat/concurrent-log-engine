from pathlib import Path
import pytest
import subprocess
import signal
import time

BUILD_DIR = Path(__file__).resolve().parent.parent / "build"


@pytest.fixture
def engine(tmp_path):
    input_file = tmp_path / "input.txt"
    input_file.touch()  # Ensure LogReader can open the file
    output_file = tmp_path / "output.log"

    logger = subprocess.Popen(
        [str(BUILD_DIR / "log_sink_daemon"), "--output", str(output_file)]
    )
    time.sleep(0.2)  # Wait for startup to finish
    ingest = subprocess.Popen(
        [str(BUILD_DIR / "log_processor_daemon"), "--input", str(input_file)]
    )
    time.sleep(0.2)  # Wait for startup to finish

    yield {
        "logger": logger,
        "ingest": ingest,
        "input_file": input_file,
        "output_file": output_file,
    }

    # Signal both daemons in parallel, wait for exit, and fail on unclean shutdowns.
    processes = (("ingest", ingest), ("logger", logger))

    for _, p in processes:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)

    errors = []
    for name, p in processes:
        try:
            return_code = p.wait(timeout=2)
            if return_code != 0:
                errors.append(f"{name} (pid={p.pid}) exited with code {return_code}")
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            errors.append(
                f"{name} (pid={p.pid}) failed to shut down gracefully on SIGTERM"
            )

    if errors:
        pytest.fail("\n".join(errors))
