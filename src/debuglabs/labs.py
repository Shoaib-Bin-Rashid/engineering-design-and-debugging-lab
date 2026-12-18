"""Fifteen reproducible production bug labs with paired buggy and fixed implementations.

Every lab uses strictly the Python standard library and exposes:
- `<lab_name>_buggy`: Empirically reproduces the real production defect.
- `<lab_name>_fixed`: Minimal, idiomatic fix preserving production invariants.
- `verify_<lab_name>`: Deterministic invariant verifier that fails on `buggy` and passes on `fixed`.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LabSpec:
    """Metadata and callables for a single debugging lab."""

    name: str
    title: str
    category: str
    buggy: Callable[..., Any]
    fixed: Callable[..., Any]
    verify: Callable[[Callable[..., Any]], None]


# ---------------------------------------------------------------------------
# Lab 01: Mutable Default Argument State Leak
# ---------------------------------------------------------------------------


def dbg_01_mutable_default_arg_leak_buggy(
    request_id: str, extra_tags: list[str] = []
) -> dict[str, Any]:
    """Mutates a default list shared across all subsequent calls."""
    extra_tags.append(f"req:{request_id}")
    return {"request_id": request_id, "tags": extra_tags}


def dbg_01_mutable_default_arg_leak_fixed(
    request_id: str, extra_tags: list[str] | None = None
) -> dict[str, Any]:
    """Allocates a fresh tag list per request without mutating defaults or caller input."""
    tags = list(extra_tags) if extra_tags is not None else []
    tags.append(f"req:{request_id}")
    return {"request_id": request_id, "tags": tags}


def verify_dbg_01(fn: Callable[..., Any]) -> None:
    first = fn("req-101")
    second = fn("req-202")
    caller_tags = ["tier:gold"]
    third = fn("req-303", caller_tags)

    assert first["tags"] == ["req:req-101"], f"Unexpected first tags: {first['tags']}"
    assert second["tags"] == ["req:req-202"], (
        f"Cross-request state bleed detected: {second['tags']}"
    )
    assert third["tags"] == ["tier:gold", "req:req-303"]
    assert caller_tags == ["tier:gold"], "Caller-owned list was mutated"


# ---------------------------------------------------------------------------
# Lab 02: Late-Binding Closure Callbacks
# ---------------------------------------------------------------------------


def dbg_02_late_binding_closure_callbacks_buggy(
    routes: list[str],
) -> list[Callable[[], str]]:
    """Captures the loop variable by reference, causing all callbacks to use the last route."""
    handlers: list[Callable[[], str]] = []
    for route in routes:
        handlers.append(lambda: f"dispatch:{route}")
    return handlers


def dbg_02_late_binding_closure_callbacks_fixed(
    routes: list[str],
) -> list[Callable[[], str]]:
    """Binds each route value eagerly at closure creation time."""
    handlers: list[Callable[[], str]] = []
    for route in routes:
        handlers.append(lambda bound_route=route: f"dispatch:{bound_route}")
    return handlers


def verify_dbg_02(fn: Callable[..., Any]) -> None:
    routes = ["/health", "/v1/payments", "/v1/webhooks"]
    callbacks = fn(routes)
    actual = [cb() for cb in callbacks]
    expected = [f"dispatch:{r}" for r in routes]
    assert actual == expected, f"Late-binding closure mismatch: {actual} != {expected}"


# ---------------------------------------------------------------------------
# Lab 03: Float Accumulator Drift in Financial Reconciliation
# ---------------------------------------------------------------------------


def dbg_03_float_accumulator_drift_buggy(
    debits: list[str], credits: list[str]
) -> bool:
    """Uses binary IEEE-754 floats for currency reconciliation."""
    debit_total = 0.0
    for amount in debits:
        debit_total += float(amount)
    credit_total = 0.0
    for amount in credits:
        credit_total += float(amount)
    return debit_total == credit_total


def _to_minor_units(amount_str: str) -> int:
    try:
        dec = Decimal(amount_str)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid monetary amount: {amount_str!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite monetary amount: {amount_str!r}")
    scaled = dec * Decimal(100)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"More than 2 fractional digits not allowed: {amount_str!r}")
    return int(scaled)


def dbg_03_float_accumulator_drift_fixed(
    debits: list[str], credits: list[str]
) -> bool:
    """Converts decimal strings to exact integer minor units before summing."""
    debit_minor = sum(_to_minor_units(amount) for amount in debits)
    credit_minor = sum(_to_minor_units(amount) for amount in credits)
    return debit_minor == credit_minor


def verify_dbg_03(fn: Callable[..., Any]) -> None:
    assert fn(["0.10", "0.20"], ["0.30"]) is True, "0.10 + 0.20 must equal 0.30"
    assert fn(["0.07"] * 1000, ["70.00"]) is True, "1000 x 0.07 must equal 70.00"
    assert fn(["19.99", "0.01"], ["20.01"]) is False, "Unbalanced ledger must return False"


# ---------------------------------------------------------------------------
# Lab 04: UTC Naive vs. Timezone-Aware Datetime Comparison
# ---------------------------------------------------------------------------


def dbg_04_utc_naive_vs_aware_comparison_buggy(
    sessions: list[tuple[str, datetime]], now_utc: datetime
) -> list[str]:
    """Compares raw timestamps directly, failing on mixed naive/aware datetimes."""
    return [sid for sid, expires_at in sessions if expires_at > now_utc]


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def dbg_04_utc_naive_vs_aware_comparison_fixed(
    sessions: list[tuple[str, datetime]], now_utc: datetime
) -> list[str]:
    """Normalizes all timestamps to aware UTC before ordering or comparison."""
    cutoff = _normalize_utc(now_utc)
    return [sid for sid, expires_at in sessions if _normalize_utc(expires_at) > cutoff]


def verify_dbg_04(fn: Callable[..., Any]) -> None:
    now_utc = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
    plus_two = timezone(timedelta(hours=2))
    sessions = [
        ("sess-naive-active", datetime(2026, 12, 18, 10, 30, 0)),
        ("sess-naive-expired", datetime(2026, 12, 18, 9, 59, 0)),
        ("sess-offset-expired", datetime(2026, 12, 18, 11, 30, 0, tzinfo=plus_two)),  # 09:30 UTC
        ("sess-offset-active", datetime(2026, 12, 18, 12, 30, 0, tzinfo=plus_two)),   # 10:30 UTC
    ]
    active = fn(sessions, now_utc)
    assert active == ["sess-naive-active", "sess-offset-active"], (
        f"Incorrect active sessions: {active}"
    )


# ---------------------------------------------------------------------------
# Lab 05: Dictionary Mutation During Iteration
# ---------------------------------------------------------------------------


def dbg_05_dict_mutation_during_iteration_buggy(
    cache: dict[str, int], now_epoch: int
) -> dict[str, int]:
    """Deletes keys from a dictionary while iterating over its live view."""
    for key, expires_at in cache.items():
        if expires_at <= now_epoch:
            del cache[key]
    return cache


def dbg_05_dict_mutation_during_iteration_fixed(
    cache: dict[str, int], now_epoch: int
) -> dict[str, int]:
    """Snapshots expired keys before mutating the dictionary."""
    expired_keys = [key for key, expires_at in cache.items() if expires_at <= now_epoch]
    for key in expired_keys:
        del cache[key]
    return cache


def verify_dbg_05(fn: Callable[..., Any]) -> None:
    cache = {"k1": 100, "k2": 500, "k3": 200, "k4": 800}
    result = fn(cache, 300)
    assert result == {"k2": 500, "k4": 800}, f"Unexpected pruned cache: {result}"


# ---------------------------------------------------------------------------
# Lab 06: Shallow Copy Aliasing Nested Tenant Config
# ---------------------------------------------------------------------------


def dbg_06_shallow_copy_nested_config_buggy(
    base_config: dict[str, Any], tenant_id: str, extra_scope: str, rpm_limit: int
) -> dict[str, Any]:
    """Shallow-copies top-level keys, aliasing nested lists and dicts across tenants."""
    cfg = base_config.copy()
    cfg["tenant_id"] = tenant_id
    cfg["scopes"].append(extra_scope)
    cfg["limits"]["rpm"] = rpm_limit
    return cfg


def dbg_06_shallow_copy_nested_config_fixed(
    base_config: dict[str, Any], tenant_id: str, extra_scope: str, rpm_limit: int
) -> dict[str, Any]:
    """Deep-copies nested structures so every tenant config is strictly isolated."""
    cfg = copy.deepcopy(base_config)
    cfg["tenant_id"] = tenant_id
    cfg["scopes"].append(extra_scope)
    cfg["limits"]["rpm"] = rpm_limit
    return cfg


def verify_dbg_06(fn: Callable[..., Any]) -> None:
    base = {"tenant_id": "template", "scopes": ["read:public"], "limits": {"rpm": 60}}
    t1 = fn(base, "tenant-a", "write:billing", 300)
    t2 = fn(base, "tenant-b", "read:audit", 120)

    assert base["scopes"] == ["read:public"], f"Template scopes corrupted: {base['scopes']}"
    assert base["limits"]["rpm"] == 60, f"Template limits corrupted: {base['limits']}"
    assert t1["scopes"] == ["read:public", "write:billing"], f"t1 scopes polluted: {t1['scopes']}"
    assert t2["scopes"] == ["read:public", "read:audit"], f"t2 scopes polluted: {t2['scopes']}"
    assert t1["limits"]["rpm"] == 300 and t2["limits"]["rpm"] == 120


# ---------------------------------------------------------------------------
# Lab 07: Regex Catastrophic Backtracking (ReDoS)
# ---------------------------------------------------------------------------

_BUGGY_SLUG_RE = re.compile(r"^([a-z0-9]+-?)+$")
_FIXED_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def dbg_07_regex_catastrophic_backtracking_buggy(slug: str) -> bool:
    """Nested quantifier causes O(2^n) backtracking on non-matching trailing input."""
    return bool(_BUGGY_SLUG_RE.match(slug))


def dbg_07_regex_catastrophic_backtracking_fixed(slug: str) -> bool:
    """Linear-time anchored regex with mutually exclusive delimiter groups."""
    if not slug or len(slug) > 256:
        return False
    return bool(_FIXED_SLUG_RE.fullmatch(slug))


def verify_dbg_07(fn: Callable[..., Any]) -> None:
    assert fn("prod-api-v2") is True
    assert fn("bad--slug") is False
    assert fn("-leading-dash") is False

    adversarial = "a" * 23 + "!"
    start = time.perf_counter()
    matched = fn(adversarial)
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    assert matched is False
    assert elapsed_ms < 25.0, (
        f"Catastrophic backtracking detected: {elapsed_ms:.2f} ms > 25.0 ms SLA"
    )


# ---------------------------------------------------------------------------
# Lab 08: Unbounded Cache Memory Leak
# ---------------------------------------------------------------------------


class _UnboundedCache:
    def __init__(self, max_size: int) -> None:
        self.max_size = max_size
        self._store: dict[str, str] = {}

    def get_or_compute(self, key: str, loader: Callable[[str], str]) -> str:
        if key not in self._store:
            self._store[key] = loader(key)
        return self._store[key]

    def size(self) -> int:
        return len(self._store)

    def contains(self, key: str) -> bool:
        return key in self._store


class _BoundedLRUCache:
    def __init__(self, max_size: int) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._store: OrderedDict[str, str] = OrderedDict()

    def get_or_compute(self, key: str, loader: Callable[[str], str]) -> str:
        if key in self._store:
            self._store.move_to_end(key)
            return self._store[key]
        value = loader(key)
        self._store[key] = value
        if len(self._store) > self.max_size:
            self._store.popitem(last=False)
        return value

    def size(self) -> int:
        return len(self._store)

    def contains(self, key: str) -> bool:
        return key in self._store


def dbg_08_unbounded_cache_memory_leak_buggy(max_size: int) -> _UnboundedCache:
    """Returns a cache that ignores max_size and grows without bound."""
    return _UnboundedCache(max_size)


def dbg_08_unbounded_cache_memory_leak_fixed(max_size: int) -> _BoundedLRUCache:
    """Returns a bounded LRU cache enforcing strict entry capacity."""
    return _BoundedLRUCache(max_size)


def verify_dbg_08(fn: Callable[..., Any]) -> None:
    cache = fn(max_size=64)
    cache.get_or_compute("hot-key", lambda k: f"val:{k}")
    for i in range(500):
        # Touch hot-key periodically so LRU retains it while evicting cold entries.
        if i % 30 == 0:
            cache.get_or_compute("hot-key", lambda k: f"val:{k}")
        cache.get_or_compute(f"cold-{i}", lambda k: f"val:{k}")

    assert cache.size() <= 64, f"Unbounded cache leak: size={cache.size()} > 64"
    assert cache.contains("hot-key") is True, "Hot key should be retained by LRU policy"


# ---------------------------------------------------------------------------
# Lab 09: Non-Atomic File Write Corruption on Mid-Write Crash
# ---------------------------------------------------------------------------


def dbg_09_partial_write_non_atomic_file_buggy(
    target_path: Path, payload: dict[str, Any], crash_after_bytes: int | None = None
) -> None:
    """Truncates and writes directly to the target file, corrupting it on mid-write crash."""
    encoded = json.dumps(payload, sort_keys=True)
    with target_path.open("w", encoding="utf-8") as fh:
        if crash_after_bytes is not None:
            fh.write(encoded[:crash_after_bytes])
            fh.flush()
            raise OSError("Simulated power loss during direct file write")
        fh.write(encoded)


def dbg_09_partial_write_non_atomic_file_fixed(
    target_path: Path, payload: dict[str, Any], crash_after_bytes: int | None = None
) -> None:
    """Writes to a sibling temp file, fsyncs, and atomically swaps via os.replace."""
    encoded = json.dumps(payload, sort_keys=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            if crash_after_bytes is not None:
                fh.write(encoded[:crash_after_bytes])
                fh.flush()
                raise OSError("Simulated power loss during temp file write")
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()
        raise


def verify_dbg_09(fn: Callable[..., Any]) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        state_file = Path(tmpdir) / "ledger_checkpoint.json"
        initial_state = {"version": 1, "committed_offset": 4200}
        state_file.write_text(json.dumps(initial_state), encoding="utf-8")

        # 1. Mid-write crash must preserve intact previous state.
        crashed = False
        try:
            fn(state_file, {"version": 2, "committed_offset": 9999}, crash_after_bytes=10)
        except OSError:
            crashed = True
        assert crashed is True

        recovered = json.loads(state_file.read_text(encoding="utf-8"))
        assert recovered == initial_state, (
            f"State corrupted after crash: {recovered} != {initial_state}"
        )

        # 2. Clean write must atomically update target.
        fn(state_file, {"version": 2, "committed_offset": 9999}, crash_after_bytes=None)
        updated = json.loads(state_file.read_text(encoding="utf-8"))
        assert updated == {"version": 2, "committed_offset": 9999}


# ---------------------------------------------------------------------------
# Lab 10: Silent Exception Swallowing in Retry Loop
# ---------------------------------------------------------------------------


def dbg_10_silent_exception_swallow_retry_buggy(
    operation: Callable[[], str], max_attempts: int = 4
) -> str | None:
    """Catches all Exceptions indiscriminately and silently returns None on failure."""
    for _ in range(max_attempts):
        try:
            return operation()
        except Exception:
            continue
    return None


def dbg_10_silent_exception_swallow_retry_fixed(
    operation: Callable[[], str],
    max_attempts: int = 4,
    retryable: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
) -> str:
    """Retries only declared transient exceptions and fails fast on deterministic bugs."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    last_error: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except retryable as exc:
            last_error = exc
            if attempt == max_attempts:
                raise
    assert last_error is not None  # pragma: no cover - defensive
    raise last_error


def verify_dbg_10(fn: Callable[..., Any]) -> None:
    # 1. Deterministic ValueError must fail immediately on attempt 1 without swallowing.
    bad_calls = 0

    def deterministic_bug() -> str:
        nonlocal bad_calls
        bad_calls += 1
        raise ValueError("Malformed JSON payload")

    raised_value_error = False
    try:
        fn(deterministic_bug, max_attempts=4)
    except ValueError:
        raised_value_error = True

    assert raised_value_error is True, "Deterministic ValueError was silently swallowed"
    assert bad_calls == 1, f"Deterministic error should not be retried (calls={bad_calls})"

    # 2. Transient TimeoutError succeeds on retry.
    transient_calls = 0

    def flaky_network() -> str:
        nonlocal transient_calls
        transient_calls += 1
        if transient_calls < 3:
            raise TimeoutError("Upstream read timeout")
        return "ok"

    assert fn(flaky_network, max_attempts=4) == "ok"
    assert transient_calls == 3


# ---------------------------------------------------------------------------
# Lab 11: Multi-Thread Race Condition (Lost Counter Updates)
# ---------------------------------------------------------------------------


def dbg_11_thread_race_counter_lost_updates_buggy(
    num_threads: int = 8, increments_per_thread: int = 50
) -> int:
    """Unsynchronized read-modify-write loses updates under concurrent thread scheduling."""
    counter = 0
    barrier = threading.Barrier(num_threads)

    def worker() -> None:
        nonlocal counter
        barrier.wait()
        for _ in range(increments_per_thread):
            snapshot = counter
            time.sleep(0.0001)  # Models work / scheduling yield between read and write
            counter = snapshot + 1

    threads = [threading.Thread(target=worker) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return counter


def dbg_11_thread_race_counter_lost_updates_fixed(
    num_threads: int = 8, increments_per_thread: int = 50
) -> int:
    """Protects the read-modify-write critical section with a threading.Lock."""
    counter = 0
    lock = threading.Lock()
    barrier = threading.Barrier(num_threads)

    def worker() -> None:
        nonlocal counter
        barrier.wait()
        for _ in range(increments_per_thread):
            with lock:
                snapshot = counter
                time.sleep(0.0001)
                counter = snapshot + 1

    threads = [threading.Thread(target=worker) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return counter


def verify_dbg_11(fn: Callable[..., Any]) -> None:
    expected = 8 * 40
    actual = fn(num_threads=8, increments_per_thread=40)
    assert actual == expected, f"Lost counter updates detected: {actual} != {expected}"


# ---------------------------------------------------------------------------
# Lab 12: Single-Pass Generator Exhaustion Reuse
# ---------------------------------------------------------------------------


def dbg_12_generator_exhaustion_reuse_buggy(
    values: Iterable[int],
) -> dict[str, int]:
    """Iterates the same single-pass generator three times, silently getting zeros after pass 1."""
    total = sum(values)
    count = sum(1 for _ in values)
    maximum = max(values, default=0)
    return {"count": count, "total": total, "max": maximum}


def dbg_12_generator_exhaustion_reuse_fixed(
    values: Iterable[int],
) -> dict[str, int]:
    """Computes count, total, and max in a single O(1)-memory streaming pass."""
    count = 0
    total = 0
    maximum: int | None = None
    for value in values:
        count += 1
        total += value
        if maximum is None or value > maximum:
            maximum = value
    return {"count": count, "total": total, "max": 0 if maximum is None else maximum}


def verify_dbg_12(fn: Callable[..., Any]) -> None:
    stream = (n for n in [12, 45, 8, 35])
    summary = fn(stream)
    assert summary == {"count": 4, "total": 100, "max": 45}, (
        f"Generator exhaustion corrupted aggregates: {summary}"
    )


# ---------------------------------------------------------------------------
# Lab 13: Invalid RFC 8259 JSON Serialization of NaN / Infinity
# ---------------------------------------------------------------------------


def dbg_13_json_nan_infinity_serialization_buggy(metrics: dict[str, float]) -> str:
    """Relies on Python's default allow_nan=True, emitting non-RFC-8259 JSON."""
    return json.dumps(metrics, sort_keys=True)


def dbg_13_json_nan_infinity_serialization_fixed(metrics: dict[str, float]) -> str:
    """Validates finite floats and enforces strict RFC 8259 serialization via allow_nan=False."""
    for key, value in metrics.items():
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Non-finite float not permitted in JSON metric {key!r}: {value}")
    return json.dumps(metrics, sort_keys=True, allow_nan=False)


def verify_dbg_13(fn: Callable[..., Any]) -> None:
    valid_json = fn({"loss": 0.42, "accuracy": 0.96})
    assert json.loads(valid_json) == {"accuracy": 0.96, "loss": 0.42}

    for bad_payload in ({"loss": float("nan")}, {"grad_norm": float("inf")}):
        rejected = False
        try:
            emitted = fn(bad_payload)
        except ValueError:
            rejected = True
        else:
            raise AssertionError(
                f"Non-standard RFC 8259 JSON emitted instead of rejecting: {emitted}"
            )
        assert rejected is True


# ---------------------------------------------------------------------------
# Lab 14: Unicode Case-Folding & Normalization Bypass on Reserved Names
# ---------------------------------------------------------------------------

_RESERVED_USERNAMES = frozenset({"admin", "root", "support", "system", "strasse"})


def dbg_14_case_folding_unicode_bypass_buggy(candidate: str) -> bool:
    """Uses naive .lower(), allowing fullwidth, zero-width, and Eszett bypasses."""
    return candidate.lower() in _RESERVED_USERNAMES


def _canonicalize_identifier(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    stripped = "".join(
        ch
        for ch in normalized
        if unicodedata.category(ch) not in {"Cf", "Cc"}
    )
    return stripped.strip().casefold()


def dbg_14_case_folding_unicode_bypass_fixed(candidate: str) -> bool:
    """Applies NFKC normalization, control/format stripping, and Unicode casefold."""
    return _canonicalize_identifier(candidate) in _RESERVED_USERNAMES


def verify_dbg_14(fn: Callable[..., Any]) -> None:
    assert fn("ADMIN") is True
    assert fn("alice_dev") is False
    # Fullwidth Latin bypass: U+FF21..U+FF2E
    assert fn("\uff21\uff24\uff2d\uff29\uff2e") is True, "Fullwidth ADMIN bypassed check"
    # Zero-width space + whitespace bypass
    assert fn(" admin\u200b ") is True, "Zero-width space bypassed check"
    # German Eszett casefold bypass: "straße" -> "strasse"
    assert fn("stra\u00dfe") is True, "Unicode casefold (Eszett) bypassed check"


# ---------------------------------------------------------------------------
# Lab 15: Symlink TOCTOU Attack on Predictable Temp Path
# ---------------------------------------------------------------------------


def dbg_15_symlink_toctou_temp_path_buggy(
    base_dir: Path, job_name: str, content: str
) -> Path:
    """Writes to a predictable temp path, following a pre-planted symlink and clobbering target."""
    target = base_dir / f"{job_name}.tmp"
    target.write_text(content, encoding="utf-8")
    return target


def dbg_15_symlink_toctou_temp_path_fixed(
    base_dir: Path, job_name: str, content: str
) -> Path:
    """Creates an unpredictable O_EXCL temp file with 0o600 permissions, immune to symlink pre-planting."""
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "_", job_name)[:32] or "export"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=base_dir,
        prefix=f"{safe_prefix}_",
        suffix=".tmp",
        delete=False,
    ) as fh:
        os.chmod(fh.name, 0o600)
        fh.write(content)
        fh.flush()
        return Path(fh.name)


def verify_dbg_15(fn: Callable[..., Any]) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        base = Path(tmpdir)
        victim_file = base / "victim_credentials.txt"
        victim_file.write_text("ORIGINAL_SECRET", encoding="utf-8")

        # Attacker pre-plants a symlink at the predictable path pointing to victim_file.
        planted_link = base / "nightly_export.tmp"
        planted_link.symlink_to(victim_file)

        out_path = fn(base, "nightly_export", "EXPORT_DATA")
        assert victim_file.read_text(encoding="utf-8") == "ORIGINAL_SECRET", (
            "Symlink TOCTOU overwrite clobbered victim file!"
        )
        assert not out_path.is_symlink(), "Output path must never be a symlink"
        assert out_path.read_text(encoding="utf-8") == "EXPORT_DATA"


# ---------------------------------------------------------------------------
# Registry of All 15 Labs
# ---------------------------------------------------------------------------

LABS: tuple[LabSpec, ...] = (
    LabSpec(
        name="dbg_01_mutable_default_arg_leak",
        title="Mutable Default Argument State Leak",
        category="State & Memory",
        buggy=dbg_01_mutable_default_arg_leak_buggy,
        fixed=dbg_01_mutable_default_arg_leak_fixed,
        verify=verify_dbg_01,
    ),
    LabSpec(
        name="dbg_02_late_binding_closure_callbacks",
        title="Late-Binding Closure Variable Capture",
        category="Closures & Scoping",
        buggy=dbg_02_late_binding_closure_callbacks_buggy,
        fixed=dbg_02_late_binding_closure_callbacks_fixed,
        verify=verify_dbg_02,
    ),
    LabSpec(
        name="dbg_03_float_accumulator_drift",
        title="IEEE-754 Float Accumulator Financial Drift",
        category="Numeric Precision",
        buggy=dbg_03_float_accumulator_drift_buggy,
        fixed=dbg_03_float_accumulator_drift_fixed,
        verify=verify_dbg_03,
    ),
    LabSpec(
        name="dbg_04_utc_naive_vs_aware_comparison",
        title="Mixed Naive vs. Timezone-Aware UTC Comparison",
        category="Time & Ordering",
        buggy=dbg_04_utc_naive_vs_aware_comparison_buggy,
        fixed=dbg_04_utc_naive_vs_aware_comparison_fixed,
        verify=verify_dbg_04,
    ),
    LabSpec(
        name="dbg_05_dict_mutation_during_iteration",
        title="Dictionary Mutation During Live Iteration",
        category="Collections & Iteration",
        buggy=dbg_05_dict_mutation_during_iteration_buggy,
        fixed=dbg_05_dict_mutation_during_iteration_fixed,
        verify=verify_dbg_05,
    ),
    LabSpec(
        name="dbg_06_shallow_copy_nested_config",
        title="Shallow Copy Nested Tenant Config Aliasing",
        category="State & Isolation",
        buggy=dbg_06_shallow_copy_nested_config_buggy,
        fixed=dbg_06_shallow_copy_nested_config_fixed,
        verify=verify_dbg_06,
    ),
    LabSpec(
        name="dbg_07_regex_catastrophic_backtracking",
        title="Catastrophic Regex Backtracking (ReDoS)",
        category="Performance & Security",
        buggy=dbg_07_regex_catastrophic_backtracking_buggy,
        fixed=dbg_07_regex_catastrophic_backtracking_fixed,
        verify=verify_dbg_07,
    ),
    LabSpec(
        name="dbg_08_unbounded_cache_memory_leak",
        title="Unbounded In-Memory Cache Growth",
        category="Resource Management",
        buggy=dbg_08_unbounded_cache_memory_leak_buggy,
        fixed=dbg_08_unbounded_cache_memory_leak_fixed,
        verify=verify_dbg_08,
    ),
    LabSpec(
        name="dbg_09_partial_write_non_atomic_file",
        title="Non-Atomic File Overwrite Corruption",
        category="Durability & Filesystem",
        buggy=dbg_09_partial_write_non_atomic_file_buggy,
        fixed=dbg_09_partial_write_non_atomic_file_fixed,
        verify=verify_dbg_09,
    ),
    LabSpec(
        name="dbg_10_silent_exception_swallow_retry",
        title="Silent Exception Swallowing in Retry Loop",
        category="Error Handling & Reliability",
        buggy=dbg_10_silent_exception_swallow_retry_buggy,
        fixed=dbg_10_silent_exception_swallow_retry_fixed,
        verify=verify_dbg_10,
    ),
    LabSpec(
        name="dbg_11_thread_race_counter_lost_updates",
        title="Multi-Thread Race Condition Lost Counter Updates",
        category="Concurrency",
        buggy=dbg_11_thread_race_counter_lost_updates_buggy,
        fixed=dbg_11_thread_race_counter_lost_updates_fixed,
        verify=verify_dbg_11,
    ),
    LabSpec(
        name="dbg_12_generator_exhaustion_reuse",
        title="Single-Pass Generator Exhaustion Reuse",
        category="Streaming & Iterators",
        buggy=dbg_12_generator_exhaustion_reuse_buggy,
        fixed=dbg_12_generator_exhaustion_reuse_fixed,
        verify=verify_dbg_12,
    ),
    LabSpec(
        name="dbg_13_json_nan_infinity_serialization",
        title="Non-RFC-8259 JSON NaN/Infinity Serialization",
        category="Data Serialization",
        buggy=dbg_13_json_nan_infinity_serialization_buggy,
        fixed=dbg_13_json_nan_infinity_serialization_fixed,
        verify=verify_dbg_13,
    ),
    LabSpec(
        name="dbg_14_case_folding_unicode_bypass",
        title="Unicode Normalization & Case-Folding Validation Bypass",
        category="Security & Input Validation",
        buggy=dbg_14_case_folding_unicode_bypass_buggy,
        fixed=dbg_14_case_folding_unicode_bypass_fixed,
        verify=verify_dbg_14,
    ),
    LabSpec(
        name="dbg_15_symlink_toctou_temp_path",
        title="Predictable Temp Path Symlink TOCTOU Overwrite",
        category="Security & Filesystem",
        buggy=dbg_15_symlink_toctou_temp_path_buggy,
        fixed=dbg_15_symlink_toctou_temp_path_fixed,
        verify=verify_dbg_15,
    ),
)

LAB_BY_NAME: dict[str, LabSpec] = {lab.name: lab for lab in LABS}
