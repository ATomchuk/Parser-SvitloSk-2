"""Unit and workflow contract tests for scripts/notify_client_module.py."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import notify_client_module as mod

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
TEST_URL = "https://example.supabase.co/functions/v1/ingest-schedule"
TEST_SECRET = "super-secret-ingest-token-xyz"


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _make_http_error(
    status: int,
    payload: dict[str, Any] | str,
    *,
    headers: dict[str, str] | None = None,
) -> urllib.error.HTTPError:
    msg = email.message.Message()
    if headers:
        for key, value in headers.items():
            msg[key] = value
    raw = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if isinstance(payload, dict)
        else payload.encode("utf-8")
    )
    return urllib.error.HTTPError(
        url=TEST_URL,
        code=status,
        msg=f"HTTP {status}",
        hdrs=msg,
        fp=io.BytesIO(raw),
    )


def _write_sample_data(
    tmp_path: Path,
    *,
    today_date: str = "2026-12-29",
    tomorrow_date: str = "2026-12-30",
    manifest_today_date: str | None = None,
    extra_today_notice: str | None = None,
) -> Path:
    data_dir = tmp_path / "data"
    gpv_dir = data_dir / "gpv"
    gpv_dir.mkdir(parents=True)

    today_content: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "today",
        "date": today_date,
        "status": "updated",
        "revision": 3,
        "generated_at": "2026-12-29T14:00:00+02:00",
        "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        "unparsed_notice": extra_today_notice,
        "subqueues": {
            "1.1": {
                "intervals": [{"from": "08:00", "to": "10:00"}],
                "grid_48": "0" * 16 + "1111" + "0" * 28,
            }
        },
    }
    tomorrow_content: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset": "gpv",
        "slice": "tomorrow",
        "date": tomorrow_date,
        "status": "initial",
        "revision": 1,
        "generated_at": "2026-12-29T16:15:00+02:00",
        "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
        "subqueues": {"1.1": {"intervals": [], "grid_48": "0" * 48}},
    }
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "data_contract": {"major": 1, "minor": 4},
        "generated_at": "2026-12-29T16:15:00+02:00",
        "datasets": {
            "gpv/today": {
                "path": "gpv/today.json",
                "schema_version": "1.0",
                "sha256": "a" * 64,
                "generated_at": "2026-12-29T14:00:00+02:00",
                "date": manifest_today_date if manifest_today_date is not None else today_date,
                "status": "ok",
            },
            "gpv/tomorrow": {
                "path": "gpv/tomorrow.json",
                "schema_version": "1.0",
                "sha256": "b" * 64,
                "generated_at": "2026-12-29T16:15:00+02:00",
                "date": tomorrow_date,
                "status": "ok",
            },
        },
    }

    (data_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (gpv_dir / "today.json").write_text(
        json.dumps(today_content, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (gpv_dir / "tomorrow.json").write_text(
        json.dumps(tomorrow_content, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data_dir


def test_build_payload_single_and_dual_keys(tmp_path: Path) -> None:
    data_dir = _write_sample_data(tmp_path)
    sent_at = datetime(2026, 12, 29, 16, 30, 0, tzinfo=UTC)

    single = mod.build_payload(data_dir, ["gpv/today"], run_id="123-1", sent_at=sent_at)
    assert single["event"] == "datasets_updated"
    assert single["sent_at"] == "2026-12-29T16:30:00+00:00"
    assert single["run_id"] == "123-1"
    assert len(single["datasets"]) == 1

    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    today = json.loads((data_dir / "gpv" / "today.json").read_text(encoding="utf-8"))
    tomorrow = json.loads((data_dir / "gpv" / "tomorrow.json").read_text(encoding="utf-8"))
    assert single["datasets"][0] == {
        "key": "gpv/today",
        "manifest": manifest["datasets"]["gpv/today"],
        "content": today,
    }

    dual = mod.build_payload(data_dir, ["gpv/today", "gpv/tomorrow"], sent_at=sent_at)
    assert dual["run_id"] == "local-20261229T163000Z"
    assert [item["key"] for item in dual["datasets"]] == ["gpv/today", "gpv/tomorrow"]
    assert dual["datasets"][1]["manifest"] == manifest["datasets"]["gpv/tomorrow"]
    assert dual["datasets"][1]["content"] == tomorrow


def test_main_sends_exact_http_contract(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = _write_sample_data(tmp_path)
    captured: list[tuple[urllib.request.Request, float]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float) -> _FakeResponse:
        captured.append((req, timeout))
        return _FakeResponse(
            json.dumps(
                {
                    "ok": True,
                    "requestId": "req-ok-1",
                    "results": [{"key": "gpv/today", "result": "accepted"}],
                }
            ).encode("utf-8"),
            status=200,
        )

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today", "--run-id", "42-1"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=fake_urlopen,
        sleep=lambda _s: None,
    )
    assert rc == 0
    assert len(captured) == 1
    req, timeout = captured[0]
    assert req.full_url == TEST_URL
    assert req.get_method() == "POST"
    assert timeout == 10.0

    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["content-type"] == "application/json; charset=utf-8"
    assert headers["x-ingest-secret"] == TEST_SECRET
    assert "authorization" not in headers

    assert isinstance(req.data, bytes)
    body = json.loads(req.data.decode("utf-8"))
    assert body["event"] == "datasets_updated"
    assert body["run_id"] == "42-1"
    assert len(body["datasets"]) == 1
    assert body["datasets"][0]["key"] == "gpv/today"

    out = capsys.readouterr()
    assert "req-ok-1" in out.out
    assert "accepted" in out.out
    assert TEST_SECRET not in out.out + out.err


def test_dry_run_skips_http_and_secrets(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = _write_sample_data(tmp_path)
    called = False

    def fail_urlopen(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal called
        called = True
        raise AssertionError("HTTP must not be called during --dry-run")

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today", "gpv/tomorrow", "--dry-run"],
        env={},
        urlopen=fail_urlopen,
        sleep=lambda _s: None,
    )
    assert rc == 0
    assert not called
    out = capsys.readouterr()
    assert "gpv/today (date=2026-12-29, revision=3)" in out.out
    assert "gpv/tomorrow (date=2026-12-30, revision=1)" in out.out
    assert "bytes=" in out.out


@pytest.mark.parametrize(
    "keys",
    [
        ["emergency/today"],
        ["planned/today"],
        ["gpv/yesterday"],
        ["gpv/today", "gpv/today"],
    ],
)
def test_main_rejects_invalid_keys(
    tmp_path: Path, keys: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _write_sample_data(tmp_path)
    called = False

    def fail_urlopen(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal called
        called = True
        raise AssertionError("HTTP must not be called for invalid keys")

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", *keys],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=fail_urlopen,
        sleep=lambda _s: None,
    )
    assert rc == 2
    assert not called
    out = capsys.readouterr()
    assert "::warning::" in out.out


def test_build_payload_rejects_date_mismatch_and_oversized_body(tmp_path: Path) -> None:
    mismatch_dir = _write_sample_data(tmp_path / "mismatch", manifest_today_date="2026-12-28")
    with pytest.raises(ValueError, match="date mismatch"):
        mod.build_payload(mismatch_dir, ["gpv/today"])

    large_dir = _write_sample_data(
        tmp_path / "large", extra_today_notice="x" * (mod.MAX_PAYLOAD_BYTES + 100)
    )
    payload = mod.build_payload(large_dir, ["gpv/today"])
    with pytest.raises(ValueError, match="exceeds limit"):
        mod.serialize_payload(payload)


@pytest.mark.parametrize("missing_var", [mod.ENV_INGEST_URL, mod.ENV_INGEST_SECRET])
def test_main_skips_gracefully_when_env_missing_or_blank(
    tmp_path: Path, missing_var: str, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _write_sample_data(tmp_path)
    env = {mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET}
    env[missing_var] = "   "
    called = False

    def fail_urlopen(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal called
        called = True
        raise AssertionError("HTTP must not be called when env var is blank")

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env=env,
        urlopen=fail_urlopen,
        sleep=lambda _s: None,
    )
    assert rc == 0
    assert not called
    out = capsys.readouterr()
    assert f"{missing_var} is not set; skipping client module notification." in out.out


@pytest.mark.parametrize(
    "result_status", ["accepted", "accepted_revision", "duplicate", "ignored_stale"]
)
def test_all_200_result_statuses_succeed_without_retry(tmp_path: Path, result_status: str) -> None:
    data_dir = _write_sample_data(tmp_path)
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        return _FakeResponse(
            json.dumps(
                {
                    "ok": True,
                    "requestId": "req-200",
                    "results": [{"key": "gpv/today", "result": result_status}],
                }
            ).encode("utf-8"),
            status=200,
        )

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=fake_urlopen,
        sleep=sleeps.append,
    )
    assert rc == 0
    assert attempts == 1
    assert sleeps == []


def test_retries_on_503_exhaustion_and_recovery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _write_sample_data(tmp_path)
    sleeps: list[float] = []
    attempts = 0

    def always_503(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(503, {"code": "unavailable", "requestId": "req-503"})

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=always_503,
        sleep=sleeps.append,
    )
    assert rc == 1
    assert attempts == 4
    assert sleeps == [10.0, 30.0, 90.0]
    out = capsys.readouterr()
    assert "::warning::" in out.out
    assert "status=503" in out.out
    assert "req-503" in out.out

    sleeps_recover: list[float] = []
    recover_attempts = 0

    def recover_on_second(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal recover_attempts
        recover_attempts += 1
        if recover_attempts == 1:
            raise _make_http_error(503, {"code": "temp_down"})
        return _FakeResponse(
            json.dumps({"ok": True, "requestId": "req-ok-2", "results": []}).encode("utf-8")
        )

    rc2 = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=recover_on_second,
        sleep=sleeps_recover.append,
    )
    assert rc2 == 0
    assert recover_attempts == 2
    assert sleeps_recover == [10.0]


@pytest.mark.parametrize(
    ("retry_after", "expected_sleeps"),
    [
        ("7", [7.0, 7.0, 7.0]),
        ("240", [90.0, 90.0, 90.0]),
        (None, [10.0, 30.0, 90.0]),
    ],
)
def test_retries_on_429_respects_retry_after_capped_at_90s(
    tmp_path: Path, retry_after: str | None, expected_sleeps: list[float]
) -> None:
    data_dir = _write_sample_data(tmp_path)
    sleeps: list[float] = []
    attempts = 0
    headers = {"Retry-After": retry_after} if retry_after is not None else None

    def always_429(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(429, {"code": "rate_limited"}, headers=headers)

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=always_429,
        sleep=sleeps.append,
    )
    assert rc == 1
    assert attempts == 4
    assert sleeps == expected_sleeps


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: urllib.error.URLError(f"connection reset while sending {TEST_SECRET}"),
        lambda: TimeoutError(f"timed out for {TEST_SECRET}"),
    ],
)
def test_retries_on_network_errors_and_redacts_secret(
    tmp_path: Path,
    exc_factory: Any,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir = _write_sample_data(tmp_path)
    sleeps: list[float] = []
    attempts = 0

    def fail_net(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        raise exc_factory()

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=fail_net,
        sleep=sleeps.append,
    )
    assert rc == 1
    assert attempts == 4
    assert sleeps == [10.0, 30.0, 90.0]
    out = capsys.readouterr()
    assert "::warning::" in out.out
    assert TEST_SECRET not in out.out + out.err
    assert "[REDACTED]" in out.out


@pytest.mark.parametrize("status", [400, 401, 409, 413, 422])
def test_no_retry_on_non_retryable_errors_and_no_secret_leak(
    tmp_path: Path, status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _write_sample_data(tmp_path)
    sleeps: list[float] = []
    attempts = 0

    def fail_client(_req: urllib.request.Request, timeout: float) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(
            status,
            {
                "code": f"err_{status}_{TEST_SECRET}",
                "requestId": f"req-{status}",
            },
        )

    rc = mod.main(
        ["--data-dir", str(data_dir), "--keys", "gpv/today"],
        env={mod.ENV_INGEST_URL: TEST_URL, mod.ENV_INGEST_SECRET: TEST_SECRET},
        urlopen=fail_client,
        sleep=sleeps.append,
    )
    assert rc == 1
    assert attempts == 1
    assert sleeps == []
    out = capsys.readouterr()
    assert "::warning::" in out.out
    assert f"status={status}" in out.out
    assert f"req-{status}" in out.out
    assert TEST_SECRET not in out.out + out.err
    assert "[REDACTED]" in out.out


def _load_wf(name: str) -> dict[Any, Any]:
    data = yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_workflow_integration_contracts() -> None:
    expected_steps = {
        "gpv-today.yml": (
            "gpv-today",
            "steps.commit-data.outputs.pushed == 'true'",
            "--keys gpv/today",
        ),
        "gpv-tomorrow.yml": (
            "gpv-tomorrow",
            "steps.commit-data.outputs.pushed == 'true'",
            "--keys gpv/tomorrow",
        ),
        "daily-rollover.yml": (
            "rollover",
            "steps.commit-data.outputs.pushed == 'true' && inputs.month == ''",
            "--keys gpv/today gpv/tomorrow",
        ),
    }
    for name, (job_id, expected_if, expected_keys) in expected_steps.items():
        wf = _load_wf(name)
        steps = wf["jobs"][job_id]["steps"]
        names = [s.get("name") for s in steps]
        pub_idx = names.index("Notify publisher of data change")
        client_idx = names.index("Notify client module (SvitloSk-2)")
        assert client_idx == pub_idx + 1
        step = steps[client_idx]
        assert step["if"] == expected_if
        assert step["continue-on-error"] is True
        assert step["env"] == {
            "SVITLOSK2_INGEST_URL": "${{ secrets.SVITLOSK2_INGEST_URL }}",
            "SVITLOSK2_INGEST_SECRET": "${{ secrets.SVITLOSK2_INGEST_SECRET }}",
        }
        assert "python3 scripts/notify_client_module.py" in step["run"]
        assert expected_keys in step["run"]

    sync_wf = _load_wf("sync-client-module.yml")
    triggers = sync_wf.get(True) or sync_wf.get("on")
    assert isinstance(triggers, dict)
    assert list(triggers.keys()) == ["workflow_dispatch"]
    assert "schedule" not in triggers
    assert sync_wf["permissions"] == {"contents": "read"}
    sync_run = sync_wf["jobs"]["sync"]["steps"][-1]["run"]
    assert "--keys gpv/today gpv/tomorrow" in sync_run
    assert "manual-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}" in sync_run

    untouched = (
        "emergency.yml",
        "planned.yml",
        "subqueues-sync.yml",
        "panel.yml",
        "watchdog.yml",
    )
    for name in untouched:
        text = (WORKFLOWS_DIR / name).read_text(encoding="utf-8")
        assert "notify_client_module" not in text
        assert "SVITLOSK2_INGEST_" not in text
