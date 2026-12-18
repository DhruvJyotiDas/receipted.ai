"""Hosted posture: the demo environment is hardened, and runtime roles get derived credentials."""

from __future__ import annotations

import pytest
from troi_core.cli import role_password, role_url
from troi_core.config import ConfigError, Settings, validate

GOOD = dict(env="demo", database_url="postgresql://troi_app:pw@db.internal:5432/troi",
            worker_database_url="postgresql://troi_worker:pw@db.internal:5432/troi",
            secret_key="s" * 40, storage_key="k" * 44, demo_mode=True, demo_password="a-demo-password",
            cookie_secure=True, allowed_origins=["https://receipted.example"])


def test_hosted_demo_accepts_a_hardened_configuration():
    validate(Settings(**GOOD))


@pytest.mark.parametrize("change,message", [
    ({"secret_key": "short"}, "TROI_SECRET_KEY"),
    ({"storage_key": ""}, "TROI_STORAGE_KEY"),
    ({"cookie_secure": False}, "secure cookies"),
    ({"demo_mode": False}, "synthetic demo data only"),
    ({"demo_password": ""}, "TROI_DEMO_PASSWORD"),
    ({"database_url": "postgresql://troi_app:@db.internal/troi"}, "password-authenticated"),
    ({"allowed_origins": ["http://receipted.example"]}, "https"),
])
def test_hosted_demo_refuses_weak_settings(change, message):
    with pytest.raises(ConfigError, match=message):
        validate(Settings(**{**GOOD, **change}))


def test_production_still_refuses_demo_mode():
    with pytest.raises(ConfigError, match="refuses TROI_DEMO_MODE"):
        validate(Settings(**{**GOOD, "env": "production"}))


def test_role_credentials_are_derived_and_swapped_into_the_url():
    a, b = role_password("x" * 40, "troi_app"), role_password("x" * 40, "troi_worker")
    assert a != b and len(a) == 64 and a == role_password("x" * 40, "troi_app")
    url = role_url("postgresql://owner:ownerpw@dpg-abc.oregon-postgres.render.com:5432/troi?sslmode=require",
                   "troi_app", a)
    assert url == f"postgresql://troi_app:{a}@dpg-abc.oregon-postgres.render.com:5432/troi?sslmode=require"
    assert "ownerpw" not in url
