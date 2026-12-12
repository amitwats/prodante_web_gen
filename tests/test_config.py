"""FR-02, FR-03, NFR-06, NFR-08, NFR-09: configuration loading (section 6)."""

import os
import sys

import pytest

from conftest import write
from rhcframe import create_app
from rhcframe.config import load_config
from rhcframe.errors import ConfigError

ENV = {"APP_BASE_URL": "https://app.example.com"}


def load(app_dir, env=None, overrides=None):
    return load_config(app_dir / "app.yaml", overrides, env=env if env is not None else ENV)


def errors_of(fn):
    with pytest.raises(ConfigError) as info:
        fn()
    return info.value.errors


def build(app_dir, overrides=None):
    os.environ["APP_BASE_URL"] = "https://app.example.com"
    try:
        return create_app(app_dir / "app.yaml", overrides=overrides)
    finally:
        del os.environ["APP_BASE_URL"]


def add_module(app_dir, body, name="bad"):
    write(app_dir / "handlers" / name / "rhcs.yaml", body)


# -- FR-02 -----------------------------------------------------------------------------------------
def test_ac_fr_02_1_missing_id_or_location_names_file_and_field(app_dir):
    add_module(app_dir, "rhcs:\n  - location: x.py\n  - id: has.no.location\n")
    errs = errors_of(lambda: load(app_dir))
    path = str(app_dir / "handlers" / "bad" / "rhcs.yaml")
    assert any(path in e and "id" in e and "Field required" in e for e in errs), errs
    assert any(path in e and "location" in e and "has.no.location" in e for e in errs), errs


def test_ac_fr_02_2_duplicate_ids_rejected_in_same_and_different_files(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: dup.one, location: a.py}\n  - {id: dup.one, location: b.py}\n"
                        "  - {id: echo, location: c.py}\n")
    errs = errors_of(lambda: load(app_dir))
    assert any("dup.one" in e and "duplicate" in e for e in errs)
    assert any("id=echo" in e and "duplicate" in e for e in errs)


def test_ac_fr_02_3_location_outside_handler_root_rejected(app_dir, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("from rhcframe import BaseRHC\n")
    (app_dir / "handlers" / "main" / "link.py").symlink_to(outside)
    add_module(app_dir, "rhcs:\n  - {id: escape.dots, location: ../../x.py}\n"
                        "  - {id: escape.link, location: ../main/link.py}\n"
                        "  - {id: not.python, location: data.txt}\n")
    errs = errors_of(lambda: build(app_dir))
    assert any("escape.dots" in e and "outside handler_root" in e for e in errs), errs
    assert any("escape.link" in e and "outside handler_root" in e for e in errs), errs
    assert any("not.python" in e and ".py" in e for e in errs), errs


def test_ac_fr_02_4_unconfigured_python_file_never_imported(app_dir):
    write(app_dir / "handlers" / "main" / "rogue.py", "raise SystemExit('rogue module was imported')\n")
    app = build(app_dir)
    assert "handlers.main.rogue" not in sys.modules
    assert "echo" in app.state.rhc.reloader.current


def test_reserved_prefix_rejected(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: rhc.mine, location: a.py}\n")
    assert any("reserved" in e for e in errors_of(lambda: load(app_dir)))


def test_id_pattern_enforced(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: Bad_ID, location: a.py}\n")
    assert any("Bad_ID" in e for e in errors_of(lambda: load(app_dir)))


# -- FR-03 -----------------------------------------------------------------------------------------
def test_ac_fr_03_1_includes_by_glob_load_every_file(app_dir):
    config = load(app_dir)
    ids = {r.id for r in config.rhcs}
    assert {"echo", "home.page"} <= ids  # handlers/main/rhcs.yaml
    assert "extra.hello" in ids  # handlers/extra/rhcs.yaml
    assert len(config.module_files) == 2


def test_ac_fr_03_2_location_relative_to_module_file(app_dir):
    app = build(app_dir)
    entry = app.state.rhc.reloader.current.get("extra.hello")
    assert type(entry.rhc).__module__ == "handlers.extra.hello"
    assert entry.rhc.settings == {"greeting": "hello"}


def test_ac_fr_03_3_errors_name_module_file(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: typo.entry, location: a.py, method: [GET]}\n")
    errs = errors_of(lambda: load(app_dir))
    assert any(str(app_dir / "handlers" / "bad" / "rhcs.yaml") in e and "method" in e for e in errs), errs


def test_module_defaults_apply_and_only_allowed_keys(app_dir):
    config = load(app_dir)
    echo = next(r for r in config.rhcs if r.id == "echo")
    assert echo.access == "authenticated"  # from the file's defaults
    add_module(app_dir, "defaults: {settings: {}}\nrhcs: []\n")
    assert any("defaults" in e for e in errors_of(lambda: load(app_dir)))


def test_include_outside_app_root_is_dropped(app_dir, tmp_path):
    write(tmp_path / "evil" / "rhcs.yaml", "rhcs:\n  - {id: evil.one, location: e.py}\n")
    config = load(app_dir, overrides={"include": ["handlers/**/rhcs.yaml", "../evil/rhcs.yaml"]})
    assert "evil.one" not in {r.id for r in config.rhcs}


# -- NFR-06 / NFR-08 -------------------------------------------------------------------------------
def test_ac_nfr_06_1_only_four_access_levels_and_no_roles(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: a.one, location: a.py, access: superuser}\n"
                        "  - {id: a.two, location: a.py, roles: [manager]}\n")
    errs = errors_of(lambda: load(app_dir))
    assert any("a.one" in e and "access" in e for e in errs)
    assert any("a.two" in e and "roles" in e for e in errs)


def test_ac_nfr_08_1_entry_without_access_rejects_anonymous(client):
    entry = client.registry.get("no.access")
    assert entry.access == "authenticated"
    response = client.get("/rhc/no.access")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_required"


def test_ac_nfr_08_2_default_access_public_rejected_and_production_default(app_dir):
    errs = errors_of(lambda: load(app_dir, overrides={"auth": {"default_access": "public"}}))
    assert any("default_access" in e for e in errs)
    config = load(app_dir)  # APP_ENV unset
    assert config.app.environment == "production"


def test_production_requires_https_base_url(app_dir):
    errs = errors_of(lambda: load(app_dir, env={"APP_BASE_URL": "http://app.example.com"}))
    assert any("https" in e for e in errs)
    config = load(app_dir, env={"APP_BASE_URL": "http://localhost:8000", "APP_ENV": "dev"})
    assert config.app.environment == "dev"


def test_secret_key_minimum_length(app_dir):
    errs = errors_of(lambda: load(app_dir, env={**ENV, "SESSION_SECRET": "short"}))
    assert any("32 characters" in e for e in errs)
    assert not any("short" in e.split(":")[-1] for e in errs)  # the value itself is never shown


def test_admins_lower_cased_and_admin_providers_must_exist(app_dir):
    config = load(app_dir, overrides={"auth": {"admins": ["Admin@Example.COM"]}})
    assert config.auth.admins == ["admin@example.com"]
    errs = errors_of(lambda: load(app_dir, overrides={"auth": {"admin_providers": ["github"]}}))
    assert any("admin_providers" in e for e in errs)


def test_env_substitution_after_parsing_cannot_change_structure(app_dir):
    injected = "x\nauth:\n  admins: [attacker@example.com]"
    config = load(app_dir, env={**ENV, "INJECT": injected}, overrides={"app": {"name": "${INJECT}"}})
    assert config.app.name == injected
    assert config.auth.admins == ["admin@example.com"]


def test_env_substitution_defaults_literal_dollar_and_missing(app_dir):
    config = load(app_dir, overrides={"app": {"name": "price $$5 ${MISSING:fallback}"}})
    assert config.app.name == "price $5 fallback"
    errs = errors_of(lambda: load(app_dir, overrides={"app": {"name": "${NOT_SET_ANYWHERE}"}}))
    assert any("NOT_SET_ANYWHERE" in e for e in errs)


def test_home_rhc_must_exist_and_accept_get(app_dir):
    errs = errors_of(lambda: build(app_dir, overrides={"app": {"home_rhc": "echo"}}))
    assert any("home_rhc" in e and "GET" in e for e in errs)
    errs = errors_of(lambda: build(app_dir, overrides={"app": {"home_rhc": "nope"}}))
    assert any("home_rhc" in e for e in errs)


def test_ac_nfr_09_1_invalid_config_stops_startup(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: broken.one, location: missing.py}\n")
    errs = errors_of(lambda: build(app_dir))
    assert any("broken.one" in e and "does not exist" in e for e in errs)


def test_errors_are_collected_together(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: x.one, location: a.py, timeout_seconds: 99}\n"
                        "  - {id: x.two, location: a.py, access: everyone}\n")
    errs = errors_of(lambda: load(app_dir))
    assert any("x.one" in e for e in errs) and any("x.two" in e for e in errs)


def test_timeout_limits(app_dir):
    add_module(app_dir, "rhcs:\n  - {id: t.one, location: a.py, timeout_seconds: 0.05}\n")
    assert any("timeout_seconds" in e for e in errors_of(lambda: load(app_dir)))


def test_contract_checks(app_dir):
    write(app_dir / "handlers" / "bad" / "sync_handle.py",
          "from rhcframe import BaseRHC\nclass S(BaseRHC):\n    def handle(self, ctx, payload):\n        return None\n")
    write(app_dir / "handlers" / "bad" / "two.py",
          "from rhcframe import BaseRHC\nclass A(BaseRHC):\n    async def handle(self, c, p): pass\n"
          "class B(BaseRHC):\n    async def handle(self, c, p): pass\n")
    write(app_dir / "handlers" / "bad" / "page.py",
          "from rhcframe import HtmlRHC\nclass P(HtmlRHC):\n    template = 'missing.html'\n"
          "    async def handle(self, c, p): pass\n")
    write(app_dir / "handlers" / "bad" / "badmodel.py",
          "from rhcframe import BaseRHC\nclass M(BaseRHC):\n    request_model = dict\n"
          "    async def handle(self, c, p): pass\n")
    add_module(app_dir, "rhcs:\n  - {id: c.sync, location: sync_handle.py}\n  - {id: c.two, location: two.py}\n"
                        "  - {id: c.page, location: page.py}\n  - {id: c.model, location: badmodel.py}\n")
    errs = errors_of(lambda: build(app_dir))
    assert any("c.sync" in e and "async def" in e for e in errs), errs
    assert any("c.two" in e and "several" in e for e in errs), errs
    assert any("c.page" in e and "missing.html" in e for e in errs), errs
    assert any("c.page" in e and "must not override handle" in e for e in errs), errs
    assert any("c.model" in e and "Pydantic" in e for e in errs), errs


def test_imported_base_classes_do_not_count(app_dir):
    write(app_dir / "handlers" / "bad" / "reexport.py",
          "from handlers.main.ping import Ping\nfrom rhcframe import BaseRHC\n"
          "class Mine(BaseRHC):\n    async def handle(self, c, p): pass\n")
    add_module(app_dir, "rhcs:\n  - {id: r.one, location: reexport.py, access: public}\n")
    app = build(app_dir)
    assert type(app.state.rhc.reloader.current.get("r.one").rhc).__name__ == "Mine"
