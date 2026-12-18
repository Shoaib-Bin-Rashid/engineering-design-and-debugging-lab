# Production Debugging & Root-Cause Postmortems (15 Labs)

Every entry below maps 1:1 to an executable reproducer (`*_buggy`) and verified fix (`*_fixed`) in [`src/debuglabs/labs.py`](../src/debuglabs/labs.py), validated automatically in [`tests/test_debug_labs.py`](../tests/test_debug_labs.py).

---

## 01. `dbg_01_mutable_default_arg_leak` — Mutable Default Argument State Leak

- **Symptom:** Audit logs and request metadata for Request B intermittently contain tags belonging to Request A, growing monotonically until worker restart.
- **Root Cause:** Python evaluates default parameter expressions (`extra_tags: list[str] = []`) once at function definition time rather than per invocation. Appending to `extra_tags` mutates the single shared list object across requests.
- **Diagnostic Signal:** Tag count per request correlates linearly with worker process uptime (`len(tags) == requests_served_since_boot`); `id(result["tags"])` is identical across calls.
- **Fix:** Default the parameter to `None`, allocate a fresh list (`list(extra_tags) if extra_tags is not None else []`), and never mutate caller-owned collections.
- **Regression Invariant:** Two consecutive calls with omitted optional arguments return strictly disjoint single-element tag lists, and caller-provided lists remain unmodified.

---

## 02. `dbg_02_late_binding_closure_callbacks` — Late-Binding Closure Variable Capture

- **Symptom:** Dynamically registered HTTP route callbacks, retry hooks, or scheduled jobs all invoke the handler for the final element of the configuration list.
- **Root Cause:** Python closures bind free variables by lexical cell reference, not by value at creation time. When the loop finishes, every lambda resolves `route` to its final loop binding.
- **Diagnostic Signal:** All routes emit identical handler labels in telemetry (`dispatch:/v1/webhooks` even when hitting `/health`).
- **Fix:** Bind the loop variable eagerly via a default parameter (`lambda bound_route=route: ...`) or `functools.partial`.
- **Regression Invariant:** Invoking the returned callback list in order returns one distinct, positionally matched result per registered route.

---

## 03. `dbg_03_float_accumulator_drift` — IEEE-754 Float Accumulator Financial Drift

- **Symptom:** Double-entry balance checks falsely reject balanced invoices (`0.10 + 0.20 != 0.30`) and batch settlement totals drift by fractional cents across 1,000+ line items.
- **Root Cause:** Binary IEEE-754 floating-point cannot represent decimal fractions like `0.1`, `0.2`, or `0.07` exactly; repeated addition compounds representation error (`0.30000000000000004`).
- **Diagnostic Signal:** Reconciliation logs show non-zero differences on the order of `1e-16` to `1e-12` despite exact decimal inputs.
- **Fix:** Parse monetary inputs as `decimal.Decimal`, validate finiteness and scale (`<= 2` decimal places), convert to exact integer minor units (`int`), and perform all sums in integer arithmetic.
- **Regression Invariant:** `["0.10", "0.20"] == ["0.30"]`, `["0.07"] * 1000 == ["70.00"]`, and any 1-cent imbalance returns `False`.

---

## 04. `dbg_04_utc_naive_vs_aware_comparison` — Mixed Naive vs. Timezone-Aware UTC Comparison

- **Symptom:** Session expiry sweep crashes with `TypeError: can't compare offset-naive and offset-aware datetimes`, or (if `.replace(tzinfo=None)` is naively applied) misclassifies non-UTC `+02:00` tokens as active/expired.
- **Root Cause:** Legacy rows deserialized without timezone metadata (`tzinfo is None`) are compared directly against UTC-aware `datetime.now(timezone.utc)` or offset-aware ISO-8601 timestamps.
- **Diagnostic Signal:** `TypeError` in expiry/cron workers immediately after mixing SQLite/legacy rows with RFC 3339 API inputs.
- **Fix:** Normalize every timestamp at the boundary via a single helper: attach `timezone.utc` to naive UTC rows and call `.astimezone(timezone.utc)` on offset-aware timestamps prior to comparison.
- **Regression Invariant:** Mixed naive-UTC and `+02:00` aware timestamps compare accurately against a UTC cutoff without raising `TypeError`.

---

## 05. `dbg_05_dict_mutation_during_iteration` — Dictionary Mutation During Live Iteration

- **Symptom:** Cache TTL sweeper crashes under load with `RuntimeError: dictionary changed size during iteration` whenever at least one key expires.
- **Root Cause:** Deleting keys from a `dict` while iterating over its live `.items()` view invalidates CPython's dictionary version guard (`ma_version_tag`).
- **Diagnostic Signal:** Sweeper passes unit tests when 0 keys expire, then crashes in production on the first expired entry.
- **Fix:** Materialize the list of expired keys first (`[k for k, exp in cache.items() if exp <= now_epoch]`), then delete in a separate loop.
- **Regression Invariant:** Sweeping a dictionary with interleaved expired and active keys deletes all expired keys cleanly and preserves all active keys.

---

## 06. `dbg_06_shallow_copy_nested_config` — Shallow Copy Nested Tenant Config Aliasing

- **Symptom:** Onboarding Tenant B silently overwrites Tenant A's rate limits and leaks Tenant A's `write:billing` permission scope into Tenant B and the global default template.
- **Root Cause:** `dict.copy()` creates a shallow copy of top-level keys only; nested mutable containers (`scopes` list, `limits` dict) remain shared references across all clones.
- **Diagnostic Signal:** `t1["scopes"] is t2["scopes"]` evaluates `True`; global base template mutates after first tenant creation.
- **Fix:** Use `copy.deepcopy(base_config)` (or immutable frozen dataclasses) when instantiating per-tenant config from templates.
- **Regression Invariant:** Mutating nested lists and dicts on Tenant A and Tenant B leaves the base template and sibling tenants completely isolated.

---

## 07. `dbg_07_regex_catastrophic_backtracking` — Catastrophic Regex Backtracking (ReDoS)

- **Symptom:** API gateway worker threads peg at 100% CPU for seconds to minutes on 25–40 character malformed slug headers, causing cascading health-check timeouts.
- **Root Cause:** Nested ambiguous quantifiers `^([a-z0-9]+-?)+$` create `O(2^n)` backtracking paths in NFA regex engines when a long run of valid characters ends in a non-matching character (`"a" * 23 + "!"`).
- **Diagnostic Signal:** CPU flamegraph shows time spent exclusively inside `_sre.Pattern.match` on short inputs (< 64 bytes).
- **Fix:** Enforce explicit input length bounds and rewrite the grammar with mutually exclusive delimiter groups (`^[a-z0-9]+(?:-[a-z0-9]+)*$`) so matching is strictly `O(n)`.
- **Regression Invariant:** Valid slugs pass, malformed slugs fail, and adversarial input `"a" * 23 + "!"` rejects in `< 25 ms` (sub-millisecond in practice).

---

## 08. `dbg_08_unbounded_cache_memory_leak` — Unbounded In-Memory Cache Growth

- **Symptom:** Stateless API containers hit cgroup OOMKill every 18–36 hours despite constant request concurrency.
- **Root Cause:** A plain `dict` lookup cache accepts a `max_size` parameter but never evicts cold entries, retaining every unique request key ever observed.
- **Diagnostic Signal:** RSS memory graph forms a sawtooth ramp directly proportional to cumulative unique key cardinality rather than active RPS.
- **Fix:** Replace the plain `dict` with a capacity-bounded LRU cache (`collections.OrderedDict` using `move_to_end` on hits and `popitem(last=False)` on overflow).
- **Regression Invariant:** Inserting 500 distinct keys into a `max_size=64` cache keeps `size() <= 64` while retaining frequently accessed hot keys.

---

## 09. `dbg_09_partial_write_non_atomic_file` — Non-Atomic File Overwrite Corruption

- **Symptom:** After an abrupt host reboot or disk-full error, checkpoint/config JSON files are left 0-byte or half-written, preventing service restart (`json.JSONDecodeError`).
- **Root Cause:** Opening the target path directly with `"w"` immediately truncates the existing file before any new bytes reach durable storage.
- **Diagnostic Signal:** Truncated trailing JSON (`{"committe`) on disk after `OSError` / `SIGKILL` during checkpoint save.
- **Fix:** Write to a sibling temporary file in the same directory/filesystem, `flush()` + `os.fsync(fd)`, then atomically replace via `os.replace(tmp_path, target_path)`; unlink the temp file on any exception.
- **Regression Invariant:** A simulated mid-write `OSError` leaves the prior valid JSON checkpoint 100% intact on disk, while a clean write atomically transitions to the new version.

---

## 10. `dbg_10_silent_exception_swallow_retry` — Silent Exception Swallowing in Retry Loop

- **Symptom:** Schema parsing bugs and invalid payloads silently drop records (`None`) while amplifying downstream load 4x via futile retries.
- **Root Cause:** Catching bare `Exception` inside a retry loop treats deterministic programming/validation errors (`ValueError`, `TypeError`) identically to transient network faults and masks total failure by returning `None`.
- **Diagnostic Signal:** Retry counters spike on deterministic `400`-class errors with zero stack traces reaching error tracking.
- **Fix:** Retry strictly an explicit tuple of transient exception classes (`(TimeoutError, ConnectionError)`), re-raise non-retryable exceptions immediately on attempt 1, and re-raise the final exception on retry exhaustion.
- **Regression Invariant:** `ValueError` propagates immediately after exactly 1 call, whereas transient `TimeoutError` retries and succeeds on attempt 3.

---

## 11. `dbg_11_thread_race_counter_lost_updates` — Multi-Thread Race Condition Lost Counter Updates

- **Symptom:** Concurrent quota accounting and telemetry counters under-report exact event totals under multi-threaded load.
- **Root Cause:** Non-atomic read-modify-write (`snapshot = counter; ...; counter = snapshot + 1`) allows multiple threads to read the same value before any thread writes back, overwriting sibling increments.
- **Diagnostic Signal:** Final counter value is non-deterministic and strictly less than `threads * increments_per_thread` whenever work or scheduling yields occur inside the update sequence.
- **Fix:** Guard the read-modify-write critical section with a `threading.Lock` (or lock-free atomic primitives where available).
- **Regression Invariant:** 8 concurrent threads executing 40 synchronized-barrier increments each produce the exact sum `320` across every run.

---

## 12. `dbg_12_generator_exhaustion_reuse` — Single-Pass Generator Exhaustion Reuse

- **Symptom:** Streaming aggregation pipeline reports non-zero `total` alongside `count=0` and `max=0` whenever callers pass a generator expression instead of a `list`.
- **Root Cause:** A generator is a single-pass iterator; `sum(values)` exhausts it on the first pass so subsequent `sum(1 for _ in values)` and `max(values)` iterate over an empty sequence silently.
- **Diagnostic Signal:** Function passes unit tests using `[12, 45, 8, 35]` but produces mathematically impossible summaries (`total=100, count=0`) in streaming production code.
- **Fix:** Compute all required summary statistics (`count`, `total`, `max`) in one single O(1)-memory pass over `values`.
- **Regression Invariant:** Passing a single-pass generator `(n for n in [12, 45, 8, 35])` returns exact `{"count": 4, "total": 100, "max": 45}`.

---

## 13. `dbg_13_json_nan_infinity_serialization` — Non-RFC-8259 JSON NaN/Infinity Serialization

- **Symptom:** Go, Rust, browser `JSON.parse`, and PostgreSQL `JSONB` consumers fail with syntax errors when ingesting metrics serialized by Python services.
- **Root Cause:** Python's `json.dumps()` defaults to `allow_nan=True`, emitting non-standard bare `NaN` and `Infinity` tokens prohibited by RFC 8259.
- **Diagnostic Signal:** Downstream parser errors referencing `Unexpected token N in JSON` / `invalid input syntax for type json`.
- **Fix:** Validate `math.isfinite()` on float metrics and pass `allow_nan=False` to `json.dumps()` so non-finite floats fail fast with `ValueError` at the producer boundary.
- **Regression Invariant:** Finite metrics serialize cleanly to valid JSON, while `float("nan")` and `float("inf")` raise `ValueError`.

---

## 14. `dbg_14_case_folding_unicode_bypass` — Unicode Normalization & Case-Folding Validation Bypass

- **Symptom:** Account registration allowlist/denylist fails to block reserved names when attackers submit fullwidth Unicode (`ＡＤＭＩＮ`), zero-width spaces (` admin\u200b `), or German Eszett (`straße` vs `strasse`).
- **Root Cause:** `.lower()` performs simple locale-insensitive 1:1 lowercasing without NFKC compatibility decomposition, control/format character stripping, or full Unicode casefolding (`ß -> ss`).
- **Diagnostic Signal:** Reserved impersonation accounts appear in database tables despite passing naive `.lower() in RESERVED` validation.
- **Fix:** Apply `unicodedata.normalize("NFKC", value)`, strip Unicode format/control categories (`Cf`, `Cc`) and surrounding whitespace, and compare using `.casefold()`.
- **Regression Invariant:** Fullwidth `"ＡＤＭＩＮ"`, zero-width `" admin\u200b "`, and `"straße"` are all detected as reserved while ordinary usernames like `"alice_dev"` pass.

---

## 15. `dbg_15_symlink_toctou_temp_path` — Predictable Temp Path Symlink TOCTOU Overwrite

- **Symptom:** Scheduled export worker running in a shared temp directory silently overwrites an unrelated sensitive file when an attacker pre-creates a symlink at the predictable `.tmp` filename.
- **Root Cause:** Writing to a predictable filename (`base_dir / f"{job_name}.tmp"`) follows pre-existing symlinks without `O_EXCL` / `O_NOFOLLOW` protection.
- **Diagnostic Signal:** Victim file contents overwritten by export payload; `lstat` reveals the expected temp path is a symlink pointing outside intended job ownership.
- **Fix:** Create an unpredictable exclusive file using `tempfile.NamedTemporaryFile(..., dir=base_dir, delete=False)` (backed by `O_CREAT | O_EXCL` with high-entropy suffix) and tighten permissions to `0o600`.
- **Regression Invariant:** With a pre-planted symlink at `nightly_export.tmp -> victim_credentials.txt`, the victim file retains `"ORIGINAL_SECRET"` and the created output file is a regular non-symlink file containing `"EXPORT_DATA"`.
