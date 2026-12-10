Migrate `/app/legacy.conf` (INI style) to `/app/config.json`.

- One top-level key per `[section]`, holding that section's settings.
- Ignore comment lines starting with `#` or `;`.
- Convert values: integers to numbers; `true`/`false`/`yes`/`no` (any case) to booleans; everything else stays a string.
