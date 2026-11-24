# havora-valkey

Repo `freehold-valkey` (interner Codename, siehe `freehold-docs/architektur/repos.md`).

Gemeinsames Valkey (Redis-kompatibel) von Havora Workspace als Broker und Cache der Module, Modul `valkey` für `havora` (CLAUDE.md: „gemeinsames Redis/Valkey“; ADR 0030: Datenbanken als eigene Module). Image `havora-valkey/valkey` aus `freehold-images` (offizielles `valkey/valkey:<version>-trixie`). Bis havora-db 0.3.0 lief Valkey im Modul `db` (Dienstnutzer `hv-db`); Vertrag und Secrets sind gleich geblieben.

Stand 0.1.0:
- Valkey 9.1 läuft rootless im Container `havora-valkey` des Dienstnutzers `hv-valkey`, nur auf `127.0.0.1:6379`, und nur, solange ein aktives Modul `valkey` nennt (erstes Modul: havora-dms mit Paperless-ngx).
- Aktiv, sobald das Paket installiert ist (Basismodul, Abhängigkeit des nutzenden Moduls); ohne Nutzer kein Container.

Ab 0.3.0 zusätzlich der Unix-Socket `/run/havora-valkey/valkey.sock` nach ADR 0037 Punkt 9 (TCP `127.0.0.1:6379` bleibt für den Übergang).

## Was `havora apply` einrichtet

| Was | Wo |
|---|---|
| Home von `hv-valkey`: Umgebung, ACL, Podman-Speicher | `<pool>/hv/valkey` → `/srv/hv/valkey` |
| Append-Only-Datei und RDB-Snapshots (`/data`) | `<pool>/hv/valkey/data` (ohne 5-Minuten-Snapshots) |
| Nutzer der Module (`valkey_users`, havora-core ≥ 0.22.0) | `/srv/hv/valkey/acl/users.acl` (0600) |
| Passwort des Verwaltungsnutzers `havora` (Secret `valkey_admin`) | `/srv/hv/valkey/valkey.env` (0600) |
| Quadlet | `/etc/containers/systemd/users/<UID>/havora-valkey.container` |
| Verzeichnis des Sockets (0750 `hv-valkey:hv-valkey-clients`): beim ersten `apply` `havora-valkey-rundir.service` (`enable`), beim Booten `systemd-tmpfiles-setup` | `/run/havora-valkey` (`/usr/lib/tmpfiles.d/havora-valkey.conf`) |
| Gruppe `hv-valkey-clients` (legt das postinst an) | `/etc/group` |
| Dienst in `havora status`: „Valkey“ (PING über den Socket; ohne Nutzer OK mit `users=0`) | `module/bin/status` |

## Valkey der Module (Schnittstelle)

Ein Modul, das einen Schlüssel-Wert-Speicher braucht (Broker für Celery, Cache), nennt ihn in `module.yaml` (havora-core ≥ 0.22.0, Modul `valkey` ab havora-core 0.33.0, README von havora-core) und hängt im Paket von `havora-valkey` ab:

```yaml
requires: [host, valkey]
groups: [hv-valkey-clients]          # Zugriff auf den Socket (ab havora-valkey 0.3.0)
valkey:
  patterns: [/0.celery.pidbox]       # optional: PSUBSCRIBE-Muster ohne Präfix
  prefix: "authelia-session:"        # optional, havora-core >= 0.121.0; Standard <modul>:
```

**Verbindung über den Unix-Socket** (ADR 0037 Punkt 9; Paket hängt von `havora-valkey (>= 0.3.0)` und für `valkey.prefix`, `socket` und `socket_url` von `havora-core (>= 0.121.0)` ab):

- Socket `/run/havora-valkey/valkey.sock` (im Container von Valkey 0666). Geschützt ist das Verzeichnis `/run/havora-valkey` (0750 `hv-valkey:hv-valkey-clients`): Durch kommen nur root, `hv-valkey` und die Gruppe `hv-valkey-clients`. Die Anmeldung mit ACL-Nutzer und Passwort bleibt trotzdem Pflicht.
- Der Dienstnutzer des Moduls kommt per `groups: [hv-valkey-clients]` in die Gruppe (havora apply: `usermod --append --groups`, danach Neustart seines Dienste-Managers). Die Gruppe legt havora-valkey an; ohne das Paket ist der Eintrag ein Fehler.
- Im Quadlet des Clients das Verzeichnis unter gleichem Pfad einbinden und die Gruppe in den Container mitnehmen (`keep-groups`, crun; ohne sie gilt die Zusatzgruppe im Container nicht mehr und das Verzeichnis ist unlesbar):

```ini
PodmanArgs=--group-add=keep-groups
Volume=/run/havora-valkey:/run/havora-valkey:ro
```

- `valkey()` liefert ab havora-core 0.121.0 `socket` (`/run/havora-valkey/valkey.sock`), `socket_dir`, `group` (`hv-valkey-clients`) und `socket_url` (`unix://<nutzer>:<passwort>@/run/havora-valkey/valkey.sock?db=0`, Format von redis-py `redis.from_url` und Celery/kombu); `host`, `port` und `url` (TCP) bleiben für den Übergang. Software mit eigenem Feld für den Socket (z. B. Authelia `session.redis.host: /run/havora-valkey/valkey.sock`) nimmt `socket`, `user` und `password` einzeln.
- `valkey.prefix`: eigenes Präfix für Software mit festem Präfix (Authelia: `authelia-session:`). Der ACL-Nutzer heißt weiter wie das Modul, sieht aber nur `<prefix>*`; `havora module purge` löscht beim Anbieter `<prefix>*`. Überlappende Präfixe aktiver Module lehnt havora-core ab.

- Valkey läuft nur, solange mindestens ein aktives Modul `valkey` nennt (`when: valkey_users` an Quadlet und Dateien). Verschwindet das letzte, entfernt `apply` das Quadlet; das Dataset bleibt.
- Je Modul ein ACL-Nutzer `<modul>` mit Passwort `valkey_<modul>`: nur Schlüssel `<modul>:*` und Kanäle `<modul>:*` (bzw. `<prefix>*`) (plus die genannten Muster wörtlich, weil Valkey bei `PSUBSCRIBE` keine Muster-Teilmengen prüft), alle Befehle außer `@admin` und `@dangerous` (`FLUSHALL`, `FLUSHDB`, `KEYS`, `CONFIG`, `DEBUG` …). Ein Modul sieht und löscht also keine Daten anderer Module. Der Client muss das Präfix setzen (Paperless: `PAPERLESS_REDIS_PREFIX=dms:`).
- `default` ohne Passwort darf nur `PING` (Healthcheck), `havora` (Secret `valkey_admin`) alles; Neuladen nach einer geänderten Nutzerliste per `ACL LOAD` ohne Neustart (prüft die ganze Datei und behält bei einem Fehler die alte).
- Die ACL-Datei darf keine Kommentare und Leerzeilen enthalten (Valkey bricht sonst den Start ab); das Template schreibt nur `user`-Zeilen.
- Persistenz: Append-Only-Datei (`appendfsync everysec`), dazu die RDB-Snapshots nach der Vorgabe von Valkey, damit Aufträge in der Warteschlange einen Neustart überstehen. `maxmemory` (`valkey.maxmemory`, Standard `160mb`) mit `volatile-lru`: verdrängt werden nur Schlüssel mit Ablaufzeit (Cache), nie Aufträge.
- Container: läuft als root des Containers, also als `hv-valkey` ohne Capabilities (liest die ACL-Datei 0600 selbst, auch bei `ACL LOAD`), `valkey-server` direkt statt des Entrypoints, `ReadOnly=true`, `NoNewPrivileges`, `DropCapability=all`; `MemoryHigh=192M`, `MemoryMax=256M`.
- Port 6379 nur auf 127.0.0.1 (Übergang, bis alle Module den Socket nutzen); havora-firewall gibt ihn nie öffentlich frei. Container der Module erreichen ihn über `169.254.1.3:6379` (`Network=pasta:--map-host-loopback,169.254.1.3`).

## Container

- Läuft als root des Containers, also als `hv-valkey` ohne Capabilities; `valkey-server` direkt statt des Entrypoints; `ReadOnly=true`, `NoNewPrivileges`, `DropCapability=all`, Tmpfs `/tmp`.
- Unix-Socket: Verzeichnis `/run/havora-valkey` unter gleichem Pfad eingebunden, `--unixsocket /run/havora-valkey/valkey.sock --unixsocketperm 666`; `ExecStartPre` entfernt einen alten Socket. Healthcheck, `ACL LOAD` (Neuladen) und der release-Hook laufen über den Socket.
- Healthcheck `valkey-cli -s /run/havora-valkey/valkey.sock ping` (Nutzer `default`), `Notify=healthy`, `HealthOnFailure=kill`, `Restart=on-failure`, `RestartSec=10s`; `MemoryHigh=192M`, `MemoryMax=256M`.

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

## Zielgruppe und bestimmungsgemäße Verwendung

Havora Workspace ist eine Software für Unternehmen, Selbstständige und Organisationen (Unternehmer im Sinne von § 14 BGB). Sie ist dafür bestimmt, von fachkundigem Personal oder einem IT-Dienstleister auf einem eigenen Server installiert und betrieben zu werden, und ausschließlich für berufliche Zwecke gedacht. Ein Angebot an Verbraucher besteht nicht.

Der Quellcode in diesem Repository wird unentgeltlich unter der AGPL-3.0-or-later veröffentlicht, ohne Gewährleistung im Rahmen dieser Lizenz. Wer die Software aus diesem Repository selbst installiert und betreibt, tut das in eigener Verantwortung; Support, Updates und Betrieb sind nur Gegenstand eines gesonderten Vertrags mit Spille IT Solutions oder einem anderen Dienstleister.

Eine Haftung ist ausgeschlossen, soweit dies gesetzlich zulässig ist; die zwingende gesetzliche Haftung, insbesondere nach dem Produkthaftungsgesetz, bleibt unberührt.

### Sicherheitsregeln

Der Betrieb setzt voraus, dass der Betreiber diese Regeln einhält:

- Betrieb nur mit eingerichteter und regelmäßig geprüfter Datensicherung.
- Automatische Updates und Snapshots nicht abschalten.
- Dienste nur bewusst nach außen freigeben.

Einzelheiten stehen im Handbuch für Administratoren unter „Sicherheitskonzept“ (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

### Sicherheitslücken melden

Vermutete Sicherheitslücken bitte vertraulich an security@havora-it.de melden, nicht als öffentliches Ticket. Ablauf und unterstützte Versionen stehen in [SECURITY.md](SECURITY.md).

### Intended use

Havora Workspace is intended for businesses, self-employed professionals and organisations, for professional use only, installed and operated by qualified staff or an IT service provider. It is not offered to consumers. The source code is published free of charge under AGPL-3.0-or-later without warranty as set out in that licence; self-installation from this repository is at your own responsibility. Liability is excluded to the extent permitted by law; mandatory statutory liability, in particular under product liability law, remains unaffected.

Security rules for operators: run the server only with a configured and regularly tested backup; do not disable automatic updates and snapshots; expose services to the internet only deliberately. Details: administrator handbook, “Security concept” (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

Please report suspected vulnerabilities privately to security@havora-it.de, not as a public issue; see [SECURITY.md](SECURITY.md).
