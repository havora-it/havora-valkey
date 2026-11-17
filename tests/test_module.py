"""Modul valkey: Vertrag, Schema, Templates, Quadlet, Statusprüfung.

Rendert wie havora-core (Jinja2, StrictUndefined, gleiche Globals), aber
ohne dessen Paket: Die CI darf das private freehold-core nicht lesen.
"""
import configparser
import json
import os
import re
import socket
import subprocess
import threading
from pathlib import Path

import jinja2
import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "module"
META = yaml.safe_load((MODULE / "module.yaml").read_text())
SCHEMA = json.loads((MODULE / "schema.json").read_text())
CONFIG = {"customer": {"timezone": "Europe/Berlin"}, "valkey": {"maxmemory": "160mb"}}
VALKEY_USERS = [{"module": "dms", "user": "dms", "prefix": "dms:", "patterns": ["/0.celery.pidbox"],
                 "secret": "valkey_dms", "host": "127.0.0.1", "port": 6379},
                {"module": "ai", "user": "ai", "prefix": "ai:", "patterns": [], "secret": "valkey_ai",
                 "host": "127.0.0.1", "port": 6379}]
RULES = ("Notify=healthy", "HealthOnFailure=kill", "Restart=on-failure", "RestartSec=10s", "MemoryHigh=",
         "MemoryMax=", "HealthCmd=")


def render(name, quadlet=False, config=CONFIG, valkey_users=VALKEY_USERS):
    e = jinja2.Environment(loader=jinja2.FileSystemLoader(str(MODULE / ("quadlet" if quadlet else "templates"))),
                           undefined=jinja2.StrictUndefined, keep_trailing_newline=True, autoescape=False)
    e.globals.update(config=config, module=META, home="/srv/hv/valkey", secret=lambda n: f"geheim-{n}",
                     valkey_users=valkey_users)
    return e.get_template(name).render()


def parse(text):
    p = configparser.ConfigParser(strict=False, interpolation=None)
    p.optionxform = str
    p.read_string(text)
    return p


def test_module_contract():
    assert META["name"] == "valkey" and META["package"] == "havora-valkey" and META["tier"] == "standard"
    assert META["user"] == "hv-valkey" and META["requires"] == ["host"]
    datasets = {d["name"]: d.get("properties", {}) for d in META["datasets"]}
    assert datasets == {"valkey": {}, "valkey/data": {"com.sun:auto-snapshot:frequent": "false"}}
    # Gleicher Name wie in havora-db 0.3.0: Der Wert bleibt beim Umstieg
    assert META["secrets"] == [{"name": "valkey_admin", "type": "token", "rotate": "restart"}]
    assert {e["template"] for e in META["files"]} == {p.name for p in (MODULE / "templates").iterdir()}
    assert {q["file"] for q in META["quadlets"]} == {p.name for p in (MODULE / "quadlet").iterdir()}
    files = {e["template"]: e for e in META["files"]}
    for entry in META["files"]:
        assert entry["mode"] == "0600" and entry["owner"] == "hv-valkey"
        assert entry["reload"] == ["havora-valkey.service"]
        # Nur, wenn ein aktives Modul Valkey nennt
        assert entry["when"] == "valkey_users"
    assert META["quadlets"] == [{"file": "havora-valkey.container", "when": "valkey_users"}]
    assert files["valkey-users.acl.j2"]["dest"] == "{{ home }}/acl/users.acl"
    assert "restart" not in files["valkey-users.acl.j2"] and files["valkey.env.j2"]["restart"] is True
    assert META["healthchecks"] == ["havora-valkey"]
    # Verzeichnis des Sockets vor den Containern (wie havora-antivirus)
    assert META["enable"] == ["havora-valkey-rundir.service"]
    assert os.access(MODULE / "bin/status", os.X_OK)


def test_rundir_packaging():
    """Socket-Verzeichnis: tmpfiles, Unit, Gruppe im postinst, Installation (ADR 0037)."""
    tmpfiles = (ROOT / "share/tmpfiles/havora-valkey.conf").read_text()
    lines = [line for line in tmpfiles.splitlines() if line and not line.startswith("#")]
    assert lines == ["d /run/havora-valkey 0750 hv-valkey hv-valkey-clients -"]
    unit = parse((ROOT / "debian/havora-valkey.havora-valkey-rundir.service").read_text())
    assert unit["Service"]["ExecStart"] == "/usr/bin/systemd-tmpfiles --create havora-valkey.conf"
    assert unit["Service"]["Type"] == "oneshot" and unit["Service"]["RemainAfterExit"] == "yes"
    postinst = (ROOT / "debian/havora-valkey.postinst").read_text()
    assert "groupadd --system hv-valkey-clients" in postinst and "getent group hv-valkey-clients" in postinst
    assert "share/tmpfiles/havora-valkey.conf usr/lib/tmpfiles.d" in (ROOT / "debian/havora-valkey.install").read_text()
    rules = (ROOT / "debian/rules").read_text()
    assert "--name=havora-valkey-rundir --no-enable --no-start" in rules


def test_schema_defaults():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    valkey = SCHEMA["properties"]["valkey"]
    assert valkey["properties"]["maxmemory"]["default"] == "160mb"
    v = jsonschema.Draft202012Validator(valkey)
    assert not list(v.iter_errors({"maxmemory": "1gb"}))
    assert list(v.iter_errors({"maxmemory": "160M"})) and list(v.iter_errors({"foo": 1}))


def test_valkey_acl():
    lines = render("valkey-users.acl.j2").splitlines()
    # Valkey erlaubt in der ACL-Datei weder Kommentare noch Leerzeilen
    assert all(line.startswith("user ") for line in lines), lines
    assert lines[0] == "user default on nopass resetkeys resetchannels -@all +ping"
    assert lines[1] == "user havora on >geheim-valkey_admin ~* &* +@all"
    assert lines[2] == ("user dms on >geheim-valkey_dms resetkeys resetchannels ~dms:* &dms:* "
                        "&dms:/0.celery.pidbox +@all -@admin -@dangerous")
    assert lines[3] == "user ai on >geheim-valkey_ai resetkeys resetchannels ~ai:* &ai:* +@all -@admin -@dangerous"
    assert len(lines) == 4
    assert render("valkey-users.acl.j2", valkey_users=[]).splitlines() == lines[:2]
    bad = [dict(VALKEY_USERS[0], patterns=["a b"])]
    try:
        render("valkey-users.acl.j2", valkey_users=bad)
    except jinja2.UndefinedError as e:
        assert "Leerzeichen" in str(e)
    else:
        raise AssertionError("Muster mit Leerzeichen angenommen")
    assert render("valkey.env.j2").splitlines()[-1] == "REDISCLI_AUTH=geheim-valkey_admin"


def test_quadlet_valkey():
    text = render("havora-valkey.container", quadlet=True)
    q = parse(text)
    c, s = q["Container"], q["Service"]
    for rule in RULES:
        assert rule in text, rule
    assert c["Image"] == "registry.havora-it.de/havora-valkey/valkey:9.1"
    assert c["ContainerName"] == "havora-valkey"
    assert re.findall(r"^PublishPort=(.*)$", text, re.M) == ["127.0.0.1:6379:6379/tcp"]
    assert c["User"] == "0:0" and c["Entrypoint"] == "valkey-server"
    assert c["ReadOnly"] == "true" and c["DropCapability"] == "all" and c["AutoUpdate"] == "registry"
    assert "--aclfile /etc/havora/users.acl" in c["Exec"] and "--maxmemory 160mb" in c["Exec"]
    assert "--maxmemory-policy volatile-lru" in c["Exec"] and "--appendonly yes" in c["Exec"]
    assert "Volume=%h/acl:/etc/havora:ro" in text and "Volume=%h/data:/data" in text
    assert "acl load" in s["ExecReload"] and q["Unit"]["ConditionPathIsMountPoint"] == "%h/data"
    # Unix-Socket nach ADR 0037 Punkt 9 (TCP bleibt für den Übergang)
    assert "Volume=/run/havora-valkey:/run/havora-valkey" in text.splitlines()
    assert "--unixsocket /run/havora-valkey/valkey.sock --unixsocketperm 666" in c["Exec"]
    assert c["HealthCmd"] == "env -u REDISCLI_AUTH valkey-cli -s /run/havora-valkey/valkey.sock ping"
    assert "-s /run/havora-valkey/valkey.sock" in s["ExecReload"]
    assert s["ExecStartPre"] == "-/usr/bin/rm -f /run/havora-valkey/valkey.sock"
    assert "geheim-" not in text


def fake_server(answer, path):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(1)

    def serve():
        conn, _ = srv.accept()
        conn.recv(100)
        conn.sendall(answer)
        conn.close()
    threading.Thread(target=serve, daemon=True).start()
    return str(path)


def run_status(tmp_path, sock, users=None):
    if users is not None:
        (tmp_path / "acl").mkdir(parents=True, exist_ok=True)
        (tmp_path / "acl" / "users.acl").write_text(
            "user default on nopass -@all +ping\nuser havora on >x ~* &* +@all\n"
            + "".join(f"user {u} on >x ~{u}:* +@all\n" for u in users))
    env = dict(os.environ, HAVORA_HOME=str(tmp_path), HAVORA_VALKEY_SOCKET=str(sock))
    return subprocess.run([str(MODULE / "bin/status")], capture_output=True, text=True, env=env).stdout.splitlines()


def test_status(tmp_path):
    # Ohne Nutzer OK ohne Verbindung (keine Ausgabe wäre UNKNOWN in havora status)
    assert run_status(tmp_path, tmp_path / "fehlt.sock") == \
        ['0 "Valkey" users=0 kein Modul nutzt Valkey, Container nicht eingerichtet']
    # Über den Unix-Socket (ADR 0037)
    assert run_status(tmp_path, fake_server(b"+PONG\r\n", tmp_path / "a.sock"), ["dms"]) == \
        ['0 "Valkey" users=1 Valkey bereit, Nutzer der Module: dms']
    assert run_status(tmp_path, fake_server(b"-NOPERM\r\n", tmp_path / "b.sock"), ["dms"])[0].startswith('2 "Valkey"')
    line = run_status(tmp_path, tmp_path / "fehlt.sock", ["dms"])[0]
    assert line.startswith('2 "Valkey"') and "nicht erreichbar" in line and "fehlt.sock" in line
