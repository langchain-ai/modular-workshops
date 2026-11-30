`/app/sales.csv` has the columns `region,product,units,unit_price`.

Compute total revenue (`units * unit_price`) per region and write it to `/app/answer.json` as a JSON object:

```json
{"revenue_by_region": {"North": 1234.56, "...": 0.0}, "top_region": "North"}
```

Rules:
- Treat region names case-insensitively and write them in title case (`south` → `South`).
- Skip rows where `units` or `unit_price` is missing.
- Round each total to 2 decimal places.
