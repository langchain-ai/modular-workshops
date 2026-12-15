Triage `/app/logs/app.log`.

Count only lines whose **log level** is `ERROR` (the second field). Lines at other levels that merely
mention "ERROR" don't count. Write `/app/report.json`:

```json
{"errors_by_service": {"checkout": 3, "...": 0}, "most_common_error_code": "E204", "total_errors": 12}
```

Include every service that has at least one ERROR line.
