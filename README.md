# havora-valkey

Repo `freehold-valkey` (interner Codename, siehe `freehold-docs/architektur/repos.md`).

Gemeinsames Valkey (Redis-kompatibel) von Havora Workspace als Broker und Cache der Module, Modul `valkey` für `havora` (CLAUDE.md: „gemeinsames Redis/Valkey“; ADR 0030: Datenbanken als eigene Module). Image `havora-valkey/valkey` aus `freehold-images` (offizielles `valkey/valkey:<version>-trixie`). Bis havora-db 0.3.0 lief Valkey im Modul `db` (Dienstnutzer `hv-db`); Vertrag und Secrets sind gleich geblieben.

Stand 0.1.0:
- Valkey 9.1 läuft rootless im Container `havora-valkey` des Dienstnutzers `hv-valkey`, nur auf `127.0.0.1:6379`, und nur, solange ein aktives Modul `valkey` nennt (erstes Modul: havora-dms mit Paperless-ngx).
- Aktiv, sobald das Paket installiert ist (Basismodul, Abhängigkeit des nutzenden Moduls); ohne Nutzer kein Container.

## Was `havora apply` einrichtet

| Was | Wo |
|---|---|
| Home von `hv-valkey`: Umgebung, ACL, Podman-Speicher | `<pool>/hv/valkey` → `/srv/hv/valkey` |
| Append-Only-Datei und RDB-Snapshots (`/data`) | `<pool>/hv/valkey/data` (ohne 5-Minuten-Snapshots) |
| Nutzer der Module (`valkey_users`, havora-core ≥ 0.22.0) | `/srv/hv/valkey/acl/users.acl` (0600) |
| Passwort des Verwaltungsnutzers `havora` (Secret `valkey_admin`) | `/srv/hv/valkey/valkey.env` (0600) |
| Quadlet | `/etc/containers/systemd/users/<UID>/havora-valkey.container` |
| Dienst in `havora status`: „Valkey“ (ohne Nutzer OK mit `users=0`) | `module/bin/status` |

## Valkey der Module (Schnittstelle)

Ein Modul, das einen Schlüssel-Wert-Speicher braucht (Broker für Celery, Cache), nennt ihn in `module.yaml` (havora-core ≥ 0.22.0, Modul `valkey` ab havora-core 0.33.0, README von havora-core) und hängt im Paket von `havora-valkey` ab:

```yaml
requires: [host, valkey]
valkey:
  patterns: [/0.celery.pidbox]   # optional: PSUBSCRIBE-Muster ohne Präfix
```

- Valkey läuft nur, solange mindestens ein aktives Modul `valkey` nennt (`when: valkey_users` an Quadlet und Dateien). Verschwindet das letzte, entfernt `apply` das Quadlet; das Dataset bleibt.
- Je Modul ein ACL-Nutzer `<modul>` mit Passwort `valkey_<modul>`: nur Schlüssel `<modul>:*` und Kanäle `<modul>:*` (plus die genannten Muster wörtlich, weil Valkey bei `PSUBSCRIBE` keine Muster-Teilmengen prüft), alle Befehle außer `@admin` und `@dangerous` (`FLUSHALL`, `FLUSHDB`, `KEYS`, `CONFIG`, `DEBUG` …). Ein Modul sieht und löscht also keine Daten anderer Module. Der Client muss das Präfix setzen (Paperless: `PAPERLESS_REDIS_PREFIX=dms:`).
- `default` ohne Passwort darf nur `PING` (Healthcheck), `havora` (Secret `valkey_admin`) alles; Neuladen nach einer geänderten Nutzerliste per `ACL LOAD` ohne Neustart (prüft die ganze Datei und behält bei einem Fehler die alte).
- Die ACL-Datei darf keine Kommentare und Leerzeilen enthalten (Valkey bricht sonst den Start ab); das Template schreibt nur `user`-Zeilen.
- Persistenz: Append-Only-Datei (`appendfsync everysec`), dazu die RDB-Snapshots nach der Vorgabe von Valkey, damit Aufträge in der Warteschlange einen Neustart überstehen. `maxmemory` (`valkey.maxmemory`, Standard `160mb`) mit `volatile-lru`: verdrängt werden nur Schlüssel mit Ablaufzeit (Cache), nie Aufträge.
- Container: läuft als root des Containers, also als `hv-valkey` ohne Capabilities (liest die ACL-Datei 0600 selbst, auch bei `ACL LOAD`), `valkey-server` direkt statt des Entrypoints, `ReadOnly=true`, `NoNewPrivileges`, `DropCapability=all`; `MemoryHigh=192M`, `MemoryMax=256M`.
- Port 6379 nur auf 127.0.0.1; havora-firewall gibt ihn nie öffentlich frei. Container der Module erreichen ihn über `169.254.1.3:6379` (`Network=pasta:--map-host-loopback,169.254.1.3`).

## Container

- Läuft als root des Containers, also als `hv-valkey` ohne Capabilities; `valkey-server` direkt statt des Entrypoints; `ReadOnly=true`, `NoNewPrivileges`, `DropCapability=all`, Tmpfs `/tmp`.
- Healthcheck `valkey-cli ping` (Nutzer `default`), `Notify=healthy`, `HealthOnFailure=kill`, `Restart=on-failure`, `RestartSec=10s`; `MemoryHigh=192M`, `MemoryMax=256M`.

## Antwortdatei

```yaml
valkey:
  maxmemory: 160mb  # unter MemoryHigh (192M) bleiben
```

## Umstieg von havora-db 0.3.0

- Das Übergangspaket `havora-db` 0.4.0 zieht `havora-postgres` und `havora-valkey` nach und stoppt das alte `havora-db-valkey` (Port 6379 frei). Das nächste `havora apply` legt `hv-valkey`, die Datasets und den Container an. Die Passwörter `valkey_<modul>` und `valkey_admin` bleiben, die Module verbinden sich neu (gleiche URL).
- **Daten werden nicht übernommen:** Valkey ist Cache bzw. Broker; verloren gehen höchstens Aufträge, die gerade in der Warteschlange standen. Den Umstieg deshalb machen, wenn die Module nichts abarbeiten. Das alte Dataset `<pool>/hv/db/valkey` bleibt liegen und kann danach von Hand entfernt werden (`zfs destroy <pool>/hv/db/valkey`).
- `db.valkey_maxmemory` heißt jetzt `valkey.maxmemory`.

## Sicherung

Update-Snapshots, Replikation und die regelmäßigen Snapshots von `havora snapshot auto` (havora-core >= 0.40.0) erfassen `valkey/data` wie jedes Dataset, nur die 5-Minuten-Snapshots (`frequent`) nicht (`com.sun:auto-snapshot:frequent=false`) (absturzkonsistent: Append-Only-Datei mit `everysec`, höchstens die letzte Sekunde fehlt). Valkey ist kein Ort für Daten, die nur dort liegen.

## Bauen und testen

```
tests/run-in-container.sh          # Lint, pytest, Paketbau, lintian, Installationstest (SUITE=trixie)
```

Image-Test (ACL, Append-Only-Datei, ACL LOAD): `freehold-images/tests/havora-valkey/valkey.sh`. E2E zusammen mit havora-dms.

## Offen

- Verdrängung bei vollem Speicher nur über `volatile-lru`; ein Modul, das Aufträge ohne Ablaufzeit anhäuft, füllt `maxmemory`, dann lehnt Valkey Schreibzugriffe ab (Dienst „Valkey“ zeigt das noch nicht).

Lizenz: AGPL-3.0-or-later.
