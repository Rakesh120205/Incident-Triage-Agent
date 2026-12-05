# Bad configuration change
Category: config_error

Symptoms: service fails to start or crash loops right after a change window, invalid configuration, missing required key, YAML parse error, unknown setting, environment variable not set.

Investigate:
- Read the startup log for the exact configuration key or line that failed validation.
- Find the most recent configuration change and who applied it.
- Diff the config against the last known good version.

Mitigate:
- Revert the configuration change and restart the service.
- Add config validation to the pipeline so this fails before reaching production.
