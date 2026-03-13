from __future__ import annotations

import importlib.util
from pathlib import Path
import urllib.error


def _load_emit_ci_result_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "emit_ci_result.py"
    spec = importlib.util.spec_from_file_location("emit_ci_result", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_bool_accepts_explicit_true_and_false_tokens():
    module = _load_emit_ci_result_module()

    true_tokens = ["1", "true", "TRUE", "yes", "Y", "on"]
    false_tokens = ["0", "false", "FALSE", "no", "N", "off"]

    assert all(module._parse_bool(token) is True for token in true_tokens)
    assert all(module._parse_bool(token) is False for token in false_tokens)


def test_parse_bool_rejects_ambiguous_tokens():
    module = _load_emit_ci_result_module()

    for token in ["", " ", "maybe", "2", "truthy"]:
        try:
            module._parse_bool(token)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for token={token!r}")


def test_read_text_returns_empty_for_non_positive_limit(tmp_path):
    module = _load_emit_ci_result_module()
    path = tmp_path / "sample.txt"
    path.write_text("abcdef", encoding="utf-8")

    assert module._read_text(str(path), limit=0) == ""
    assert module._read_text(str(path), limit=-5) == ""


def test_read_text_truncates_safely_for_small_positive_limits(tmp_path):
    module = _load_emit_ci_result_module()
    path = tmp_path / "sample.txt"
    path.write_text("abcdef", encoding="utf-8")

    assert module._read_text(str(path), limit=1) == "."
    assert module._read_text(str(path), limit=2) == ".."
    assert module._read_text(str(path), limit=3) == "..."


def test_read_text_returns_empty_when_existing_path_is_unreadable(tmp_path):
    module = _load_emit_ci_result_module()

    # Reading a directory as text raises IsADirectoryError (OSError subclass).
    assert module._read_text(str(tmp_path), limit=100) == ""


def test_request_json_returns_zero_status_for_url_errors(monkeypatch):
    module = _load_emit_ci_result_module()

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(module.urllib.request, "urlopen", _boom)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert "URLError" in content
    assert "connection refused" in content


def test_request_json_returns_zero_status_for_payload_json_encoding_type_errors():
    module = _load_emit_ci_result_module()

    code, content = module._request_json(
        "POST",
        "http://example.invalid/events",
        {"bad": object()},
    )

    assert code == 0
    assert "TypeError" in content
    assert "not JSON serializable" in content


def test_request_json_returns_zero_status_for_malformed_url(monkeypatch):
    module = _load_emit_ci_result_module()

    def _bad_request(*_args, **_kwargs):
        raise ValueError("unknown url type")

    monkeypatch.setattr(module.urllib.request, "Request", _bad_request)

    code, content = module._request_json("POST", "not-a-valid-url", {"ok": True})

    assert code == 0
    assert "ValueError" in content
    assert "unknown url type" in content


def test_request_json_returns_zero_status_for_non_string_method():
    module = _load_emit_ci_result_module()

    code, content = module._request_json(123, "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert content == "TypeError: method must be str"


def test_request_json_returns_zero_status_for_blank_method():
    module = _load_emit_ci_result_module()

    code, content = module._request_json("  \n\t  ", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert content == "ValueError: method must not be blank"


def test_request_json_returns_zero_status_for_type_error_during_request_build(monkeypatch):
    module = _load_emit_ci_result_module()

    def _bad_request(*_args, **_kwargs):
        raise TypeError("url must be str")

    monkeypatch.setattr(module.urllib.request, "Request", _bad_request)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert "TypeError" in content
    assert "url must be str" in content


def test_request_json_returns_zero_status_for_timeout_errors(monkeypatch):
    module = _load_emit_ci_result_module()

    def _timeout(*_args, **_kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(module.urllib.request, "urlopen", _timeout)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert "TimeoutError" in content
    assert "timed out" in content


def test_request_json_returns_zero_status_for_os_errors(monkeypatch):
    module = _load_emit_ci_result_module()

    def _os_error(*_args, **_kwargs):
        raise OSError("network stack unavailable")

    monkeypatch.setattr(module.urllib.request, "urlopen", _os_error)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert "OSError" in content
    assert "network stack unavailable" in content


def test_request_json_returns_zero_status_for_type_error_during_send(monkeypatch):
    module = _load_emit_ci_result_module()

    def _type_error(*_args, **_kwargs):
        raise TypeError("bad opener state")

    monkeypatch.setattr(module.urllib.request, "urlopen", _type_error)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 0
    assert "TypeError" in content
    assert "bad opener state" in content


def test_request_json_handles_http_error_with_unreadable_body(monkeypatch):
    module = _load_emit_ci_result_module()

    class _UnreadableHTTPError(urllib.error.HTTPError):
        def __init__(self):
            super().__init__(
                url="http://example.invalid/events",
                code=500,
                msg="internal error",
                hdrs=None,
                fp=None,
            )

        def read(self):
            raise OSError("socket closed")

    def _raise_http_error(*_args, **_kwargs):
        raise _UnreadableHTTPError()

    monkeypatch.setattr(module.urllib.request, "urlopen", _raise_http_error)

    code, content = module._request_json("POST", "http://example.invalid/events", {"ok": True})

    assert code == 500
    assert "OSError" in content
    assert "socket closed" in content


def test_main_returns_2_for_invalid_passed_value(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "maybe",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid --passed value" in captured.err


def test_main_rejects_blank_eventstore_url(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "  \n\t  ",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not be blank" in captured.err



def test_main_rejects_eventstore_url_without_http_scheme(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "ftp://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must use http or https" in captured.err



def test_main_rejects_eventstore_url_without_host(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http:///events",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must include a host" in captured.err



def test_main_rejects_eventstore_url_with_path(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid/events",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include a path" in captured.err



def test_main_rejects_eventstore_url_with_path_parameters(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid/;token=secret",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include path parameters" in captured.err



def test_main_rejects_eventstore_url_with_query(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid?token=secret",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include query or fragment" in captured.err



def test_main_rejects_eventstore_url_with_fragment(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid#frag",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include query or fragment" in captured.err


def test_main_rejects_eventstore_url_with_username(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://alice@example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include user info" in captured.err


def test_main_rejects_eventstore_url_with_password(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://alice:secret@example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not include user info" in captured.err


def test_main_rejects_eventstore_url_with_whitespace_in_host(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example .invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must not contain whitespace" in captured.err


def test_main_rejects_eventstore_url_with_invalid_port(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid:abc",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must include a valid port" in captured.err


def test_main_rejects_eventstore_url_with_out_of_range_port(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid:70000",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: eventstore-url must include a valid port" in captured.err


def test_main_accepts_eventstore_url_with_ipv6_literal_host(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://[::1]:8080",
            "--passed",
            "true",
            "--repo-ref",
            "refs/tags/gen-2-anchor",
            "--commit-sha",
            "deadbeef",
        ],
    )

    monkeypatch.setattr(module, "_read_text", lambda *_args, **_kwargs: "")

    calls = []

    def _fake_request_json(method, url, payload, timeout=15):
        calls.append((method, url, payload, timeout))
        if url.endswith("/sources"):
            return 201, "ok"
        if url.endswith("/events"):
            return 201, "ok"
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(module, "_request_json", _fake_request_json)

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 0
    assert "commit_ci_result emitted" in captured.out
    assert [url for _, url, _, _ in calls] == [
        "http://[::1]:8080/sources",
        "http://[::1]:8080/events",
    ]


def test_main_rejects_blank_source_id(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--source-id",
            "  \n\t  ",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: source-id must not be blank" in captured.err



def test_main_rejects_blank_repo_ref(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "  \n\t  ",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: repo-ref must not be blank" in captured.err



def test_main_rejects_repo_ref_with_whitespace(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main branch",
            "--commit-sha",
            "deadbeef",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: repo-ref must not contain whitespace" in captured.err



def test_main_rejects_repo_ref_without_refs_prefix(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "main",
            "--commit-sha",
            "deadbeef",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: repo-ref must start with 'refs/'" in captured.err



def test_main_rejects_repo_ref_with_empty_suffix(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/",
            "--commit-sha",
            "deadbeef",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: repo-ref must include a name after 'refs/'" in captured.err



def test_main_rejects_repo_ref_with_empty_segments(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    for repo_ref in ("refs//heads/main", "refs/heads/main/", "refs//"):
        monkeypatch.setattr(
            module.sys,
            "argv",
            [
                "emit_ci_result.py",
                "--eventstore-url",
                "http://example.invalid",
                "--passed",
                "true",
                "--repo-ref",
                repo_ref,
                "--commit-sha",
                "deadbeef",
            ],
        )

        rc = module.main()

        captured = capsys.readouterr()
        assert rc == 2
        assert "Invalid argument: repo-ref must not contain empty path segments" in captured.err



def test_main_rejects_blank_commit_sha(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "\t\n ",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: commit-sha must not be blank" in captured.err



def test_main_rejects_commit_sha_with_whitespace(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc 123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: commit-sha must not contain whitespace" in captured.err



def test_main_rejects_commit_sha_that_is_too_short(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "abc123",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: commit-sha must be 7 to 64 hexadecimal characters" in captured.err



def test_main_rejects_commit_sha_that_is_not_hex(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/heads/main",
            "--commit-sha",
            "zzzzzzz",
        ],
    )

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid argument: commit-sha must be hexadecimal" in captured.err



def test_main_accepts_40_char_hex_commit_sha(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    commit_sha = "a" * 40
    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/tags/gen-2-anchor",
            "--commit-sha",
            commit_sha,
        ],
    )

    monkeypatch.setattr(module, "_read_text", lambda *_args, **_kwargs: "")

    calls = []

    def _fake_request_json(method, url, payload, timeout=15):
        calls.append((method, url, payload, timeout))
        if url.endswith("/sources"):
            return 201, "ok"
        if url.endswith("/events"):
            return 201, "ok"
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(module, "_request_json", _fake_request_json)

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 0
    assert "commit_ci_result emitted" in captured.out
    assert len(calls) == 2
    _, event_url, event_payload, _ = calls[1]
    assert event_url.endswith("/events")
    assert event_payload["data"]["commit_sha"] == commit_sha



def test_main_uses_test_output_as_build_log_fallback(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/tags/gen-2-anchor",
            "--commit-sha",
            "deadbeef",
            "--branch",
            "main",
        ],
    )

    monkeypatch.setattr(module, "_read_text", lambda *_args, **_kwargs: "test-output")

    calls = []

    def _fake_request_json(method, url, payload, timeout=15):
        calls.append((method, url, payload, timeout))
        if url.endswith("/sources"):
            return 201, "ok"
        if url.endswith("/events"):
            return 201, "ok"
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(module, "_request_json", _fake_request_json)

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 0
    assert "commit_ci_result emitted" in captured.out

    assert len(calls) == 2
    _, event_url, event_payload, _ = calls[1]
    assert event_url.endswith("/events")
    assert event_payload["data"]["test_output"] == "test-output"
    assert event_payload["data"]["build_log"] == "test-output"


def test_main_normalizes_branch_whitespace_before_event_emission(monkeypatch, capsys):
    module = _load_emit_ci_result_module()

    monkeypatch.setattr(
        module.sys,
        "argv",
        [
            "emit_ci_result.py",
            "--eventstore-url",
            "http://example.invalid",
            "--passed",
            "true",
            "--repo-ref",
            "refs/tags/gen-2-anchor",
            "--commit-sha",
            "deadbeef",
            "--branch",
            "  main\n\t  ",
        ],
    )

    monkeypatch.setattr(module, "_read_text", lambda *_args, **_kwargs: "")

    calls = []

    def _fake_request_json(method, url, payload, timeout=15):
        calls.append((method, url, payload, timeout))
        if url.endswith("/sources"):
            return 201, "ok"
        if url.endswith("/events"):
            return 201, "ok"
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(module, "_request_json", _fake_request_json)

    rc = module.main()

    captured = capsys.readouterr()
    assert rc == 0
    assert "commit_ci_result emitted" in captured.out

    assert len(calls) == 2
    _, event_url, event_payload, _ = calls[1]
    assert event_url.endswith("/events")
    assert event_payload["data"]["branch"] == "main"
