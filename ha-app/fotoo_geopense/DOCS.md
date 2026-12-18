# Phone Geopense

The existing Home Assistant integration still receives photo metadata. This add-on separately stores complete Y700 v3 SQLite snapshots in its own persistent /data, not in the inbox. The administrator-only HA web UI accepts a standalone SQLite export up to 8 MiB and displays the latest and previous verified snapshot with a migration download. The snapshot is checked read-only; same-byte resubmissions do not rotate the previous good copy, and malformed submissions leave both copies untouched. To migrate, download a snapshot and import it into a compatible Y700 app. No photograph, password or Home Assistant token belongs in a snapshot. Include this add-on when backing up Home Assistant if the HA machine also needs a recovery copy.

The upload route is administrator Ingress only. No published port, public API, Y700 build, daily push or Core restart is configured by this add-on update. Future unattended sync requires a separate scoped path and a compatible tablet client.

The add-on reads and downloads the automated archive via Core. Manual imports are separate app-local fallback archives because Supervisor does not proxy a PUT to Core. Both recovery sources are visible to an administrator only.
