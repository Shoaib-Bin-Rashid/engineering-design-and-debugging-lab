# 05. Line-Rate DNS Anomaly Triage Pipeline

## 1. Problem Statement & Non-Functional Requirements

Design a passive network security telemetry pipeline that inspects enterprise recursive DNS traffic at line rate to detect DNS tunneling (data exfiltration over TXT/CNAME/NULL labels), Domain Generation Algorithms (DGAs), fast-flux C2 infrastructure, and NXDOMAIN floods in near real time.

### Concrete SLOs & Scale Targets
- **Ingestion Rate:** 250,000 DNS query/response pairs per second sustained; 1,000,000 QPS peak during DDoS or worm outbreaks (~1.2 Gbps wire-rate DNS payload).
- **Packet Loss Tolerance:** < 0.01% packet drop at sensor capture NIC under 1M QPS burst.
- **Detection Latency:** End-to-end query-to-alert latency p95 <= 2.0 seconds, p99 <= 5.0 seconds.
- **False Positive Budget:** <= 15 high-severity SOC alerts per 100M queries (<= 0.000015% false-positive rate) via allowlist enrichment and behavioral scoring.
- **Storage Retention:** 14 days hot searchable ClickHouse telemetry; 180 days Parquet cold archive in object storage.

## 2. System Architecture

```mermaid
flowchart LR
    TAP["Network TAP / Resolver Mirror\n(dnstap / AF_XDP)"] --> Sensor["Edge DNS Sensor\n(eBPF / Rust Parser)"]
    Sensor -->|"Batch Protobuf\n(zstd compressed)"| Kafka["Kafka Ingest Topic\nPartitioned by eTLD+1"]
    Kafka --> Flink["Streaming Feature & Triage Engine\n(Windowed Entropy + NXDOMAIN Ratio)"]
    Flink -->|"Lookup"| Intel["In-Memory Enrichment\n(Tranco Top-1M + Public Suffix + TI)"]
    Flink -->|"Score >= Threshold"| AlertBus["SOC Alert Queue\n(SOAR / SIEM Webhook)"]
    Kafka -->|"Raw & Enriched"| ClickHouse[("ClickHouse Cluster\n14d Hot Telemetry")]
    ClickHouse -->|"Hourly Compaction"| Parquet[("S3 Parquet Archive\n180d Cold")]
```

## 3. Data Model & API Contract

### Normalized Event Schema (Protobuf / ClickHouse)

```sql
CREATE TABLE dns_events (
    ts_utc          DateTime64(3),
    sensor_id       LowCardinality(String),
    client_ip       IPv6,
    qname           String,
    etld_plus_1     String,
    subdomain_len   UInt16,
    label_entropy   Float32,
    qtype           LowCardinality(String),
    rcode           LowCardinality(String),
    ttl_min         UInt32,
    response_ips    Array(IPv6),
    bytes_out       UInt16
) ENGINE = MergeTree()
PARTITION BY toYYYYMMDD(ts_utc)
ORDER BY (etld_plus_1, client_ip, ts_utc)
TTL ts_utc + INTERVAL 14 DAY;
```

### Triage Alert Webhook Payload

```json
{
  "alert_id": "dns_anom_90812",
  "detected_at": "2026-12-18T06:14:22Z",
  "category": "DNS_TUNNELING_SUSPECTED",
  "severity": "HIGH",
  "client_ip": "10.42.18.91",
  "etld_plus_1": "exfil-sync.example",
  "window_seconds": 60,
  "features": {
    "unique_subdomains": 412,
    "mean_label_entropy": 4.78,
    "txt_query_ratio": 0.94,
    "nxdomain_ratio": 0.02,
    "total_qname_bytes": 49120
  },
  "recommended_action": "SINKHOLE_DOMAIN_AND_ISOLATE_HOST"
}
```

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Capture mechanism | Resolver `dnstap` Unix socket + `AF_XDP` zero-copy NIC fallback | `libpcap` standard kernel socket capture | `libpcap` drops packets above ~150k pps due to kernel-to-userspace copies; `dnstap` gives pre-parsed resolver views including internal client IPs before NAT, while `AF_XDP` handles raw mirrored links at line rate. |
| Partition key in Kafka | Hash of `etld_plus_1` (registrable domain) | Hash of `client_ip` only | Tunneling spreads across bot hosts or concentrates on one C2 domain; partitioning by `etld_plus_1` keeps domain-level cardinality and entropy aggregations strictly local to one stream worker without cross-node shuffles. |
| Anomaly scoring | Hybrid deterministic rules + lightweight character-bigram DGA classifier (< 0.1 ms/event) | Heavy deep-learning transformer inference per DNS packet | 1M QPS cannot afford GPU round-trips per query; fast statistical pre-filters discard 99.7% of benign allowlisted domains (CDN, OCSP, cloud telemetry) before scoring. |
| Cardinality tracking | HyperLogLog++ sketches per `(client_ip, etld_plus_1)` 5-minute tumbling window | Exact `HashSet<String>` of every subdomain | Exact sets OOM under NXDOMAIN water-torture attacks (millions of random subdomains); HLL++ uses ~1.5 KB fixed memory with < 2% error. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| DNS water-torture / NXDOMAIN flood (10x traffic spike) | Kafka consumer lag > 10 s or sensor ring-buffer drops > 0.1% | Sensor activates adaptive sampling for known-benign allowlisted CDNs while preserving 100% of NXDOMAIN and high-entropy queries | Autoscale Flink task managers; push emergency rate-cap policy to recursive resolvers. |
| Alert fatigue from benign high-entropy SaaS domains (e.g., `*.dkim`, anti-spam DNSBLs, CDN hashes) | Single `etld_plus_1` triggers > 50 alerts/hour across > 20 hosts | Dynamic suppression + automated analyst feedback loop promoting verified DNSBL/CDN patterns to signed allowlist | Review suppression audit log weekly so attackers cannot piggyback on over-broad wildcards. |
| Malformed / truncated UDP DNS packets (parser fuzzing) | Sensor decode error counter spikes | Zero-copy bounds-checked Rust parser drops malformed frames safely without panicking and logs sampled hex digest | Inspect pcap sample for protocol evasion (compression pointer loops, oversized EDNS0). |
| ClickHouse ingestion backpressure | Write queue depth > 80% or merge pool saturation | Decoupled consumer groups: real-time triage Flink job runs independently from ClickHouse sink so alerts never stall | Temporarily flush overflow batches directly to S3 Parquet and backfill ClickHouse post-incident. |

## 6. Security & Observability Invariants

- **Passive Non-Blocking Guarantee:** Sensors operate strictly out-of-band (mirror/TAP or async `dnstap` ring buffer with drop-on-full), ensuring pipeline degradation can never stall enterprise DNS resolution.
- **Compression Pointer Loop Protection:** DNS name decompression strictly enforces RFC 1035 forward-offset bounds and a max jump depth of 16 hops to prevent CPU spin DoS.
- **Privacy & Compliance:** Client IP fields are hashed or access-controlled via RBAC views for non-SOC analysts; raw payloads are stripped of EDNS Client Subnet PII where not required.
- **Key Metrics & Alerts:** `dns_sensor_packet_drop_ratio` (alert > 0.001), `dns_triage_e2e_latency_ms` (alert p99 > 5000 ms), `dns_alert_dedup_rate`, `dns_kafka_consumer_lag_records`.
