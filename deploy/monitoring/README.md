# Monitoring (Prometheus + Grafana)

Dev-only stack for the connector metrics that exist in the code today.

```bash
export GRAFANA_ADMIN_PASSWORD='<choose one>'   # never commit it
docker compose -f deploy/monitoring/docker-compose.monitoring.yml up
```
Prometheus: http://127.0.0.1:9090 · Grafana: http://127.0.0.1:3000 (dashboard: QORVEXA / Connector health).

## What works now / what is pending
- **Pending:** the backend has no `/metrics` route yet (needs approved change in `api/app.py`), so the scrape target is DOWN and the dashboard is empty until then. The connector code already fills a `MetricsRegistry`; `registry.render()` produces the Prometheus text.
- Metrics covered: `qorvexa_connector_up`, `_messages_total{outcome}`, `_connection_failures_total`, `qorvexa_opcua_node_errors_total{category}`, `qorvexa_historian_fetches_total{status}`.
- Not covered (no such metrics yet): HTTP latency/errors, twin run duration, telemetry quality counts.
- Alerts are `info`/`warning` only and advisory. No alert routing (Alertmanager) is configured.
- `tests/test_monitoring_configs.py` checks every metric used here exists in the source.
