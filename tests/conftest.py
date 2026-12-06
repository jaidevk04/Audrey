"""Shared fixtures.

``real_erp``: the ERPNext in Audrey/.env, for a module's end-to-end test. Skipped unless
``ERP_TEST=1`` (and ERPNext answers), so the normal suite never needs ERPNext.
``fake_erp``: the in-memory stand-in, for everything else.
"""

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from audrey.erp.fake import FakeErp

ROOT = Path(__file__).resolve().parents[1]

# The server reads .env on import; with a real ERP key there, every story a test plays through the server's
# hub would be written to the real ERPNext. Tests never do that: only the real_erp tests below talk to it.
os.environ["ERP_SYNC"] = "0"


@pytest.fixture
def fake_erp():
    return FakeErp()


@pytest.fixture
def real_erp():
    if os.environ.get("ERP_TEST") != "1":
        pytest.skip("set ERP_TEST=1 to run against the ERPNext in .env")
    load_dotenv(ROOT / ".env")
    from audrey.erp.client import ErpClient
    erp = ErpClient()
    if not erp.ping():
        pytest.skip(f"ERPNext not reachable at {erp.url}")
    return erp
