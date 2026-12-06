"""Make a fresh ERPNext ready for Audrey, or bring an existing one up to date.

    .venv/bin/python scripts/erp_seed.py            # ERPNext from the quick start on http://localhost:8080

1. Logs in as Administrator (the quick start's password; set ERP_ADMIN_PASSWORD otherwise) and,
   on a new site, completes the setup wizard for the company "Audrey Motors".
2. Creates Audrey's API user (audrey@plant.local), makes a key for it, and writes ERP_URL,
   ERP_API_KEY and ERP_API_SECRET into Audrey/.env.
3. Runs every seed step, in order: the base masters in audrey/erp/seed.py, then each
   demo-step module's own data. Every step is safe to run again.

Only for a local, throwaway ERPNext.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from audrey.erp import names as N  # noqa: E402
from audrey.erp import seed as _base  # noqa: E402,F401  (registers the base steps)
from audrey.erp.client import ErpClient, ErpError  # noqa: E402
from audrey.erp.link import SEED_STEPS, load_modules  # noqa: E402

API_ROLES = ["System Manager", "Stock Manager", "Stock User", "Purchase Manager", "Purchase User", "Sales Manager", "Sales User",
             "Manufacturing Manager", "Manufacturing User", "Quality Manager", "Maintenance Manager", "Maintenance User",
             "Accounts User", "Accounts Manager", "Item Manager", "Purchase Master Manager", "Sales Master Manager", "Support Team",
             "Projects User", "Projects Manager", "Report Manager", "Prepared Report User", "Analytics", "Delivery Manager",
             "Delivery User", "Fulfillment User", "Workspace Manager",
             "HR User"]   # breakdown: Employees for Downtime Entry operators


def admin_session(url: str) -> httpx.Client:
    http = httpx.Client(base_url=url, timeout=600)
    r = http.post("/api/method/login", data={"usr": "Administrator", "pwd": os.environ.get("ERP_ADMIN_PASSWORD", "admin")})
    r.raise_for_status()
    return http


def setup_wizard(http: httpx.Client) -> None:
    done = http.get("/api/method/frappe.client.get_value",
                    params={"doctype": "Company", "filters": json.dumps({"company_name": N.COMPANY}), "fieldname": "name"})
    if done.status_code == 200 and (done.json().get("message") or {}).get("name"):
        print("setup wizard: done already")
        return
    y = date.today().year if date.today().month >= 4 else date.today().year - 1
    args = {
        "language": "English", "country": "India", "timezone": "Asia/Kolkata", "currency": "INR",
        "full_name": "Plant Admin", "email": "admin@plant.local",
        "company_name": N.COMPANY, "company_abbr": N.ABBR, "chart_of_accounts": "Standard",
        "fy_start_date": f"{y}-04-01", "fy_end_date": f"{y + 1}-03-31", "setup_demo": 0, "domains": ["Manufacturing"],
    }
    print("setup wizard: completing (takes a minute)")
    r = http.post("/api/method/frappe.desk.page.setup_wizard.setup_wizard.setup_complete", data={"args": json.dumps(args)})
    if r.status_code >= 400:
        sys.exit(f"setup wizard failed: {r.status_code} {r.text[:800]}")


def api_user(http: httpx.Client) -> tuple[str, str]:
    exists = http.get(f"/api/resource/User/{N.API_USER}")
    if exists.status_code == 404:
        http.post("/api/resource/User", json={
            "email": N.API_USER, "first_name": "Audrey", "user_type": "System User", "send_welcome_email": 0,
            "roles": [{"role": r} for r in API_ROLES]}).raise_for_status()
    return http.get(f"/api/resource/User/{N.API_USER}").json()["data"].get("api_key"), ""


def grant_roles(http: httpx.Client) -> None:
    """Give Audrey's API user every role in API_ROLES (modules may add to the list in later runs)."""
    have = {r["role"] for r in http.get(f"/api/resource/User/{N.API_USER}").json()["data"]["roles"]}
    missing = [r for r in API_ROLES if r not in have]
    if missing:
        roles = [{"role": r} for r in sorted(have)] + [{"role": r} for r in missing]
        http.put(f"/api/resource/User/{N.API_USER}", json={"roles": roles}).raise_for_status()
        print(f"API user: added roles {', '.join(missing)}")


def new_key(http: httpx.Client) -> tuple[str, str]:
    r = http.post("/api/method/frappe.core.doctype.user.user.generate_keys", data={"user": N.API_USER})
    r.raise_for_status()
    secret = r.json()["message"]["api_secret"]
    key = http.get(f"/api/resource/User/{N.API_USER}").json()["data"]["api_key"]
    return key, secret


def write_env(values: dict[str, str]) -> None:
    env = ROOT / ".env"
    if not env.exists():
        example = ROOT / ".env.example"
        env.write_text(example.read_text() if example.exists() else "")
    lines = [ln for ln in env.read_text().splitlines() if ln.split("=", 1)[0].strip() not in values]
    env.write_text("\n".join(lines + [f"{k}={v}" for k, v in values.items()]) + "\n")
    os.environ.update(values)


def main() -> None:
    url = os.environ.get("ERP_URL", "http://localhost:8080")
    http = admin_session(url)
    setup_wizard(http)
    erp = ErpClient(url)
    api_user(http)
    grant_roles(http)
    if not erp.configured or not erp.ping():
        key, secret = new_key(http)
        write_env({"ERP_URL": url, "ERP_API_KEY": key, "ERP_API_SECRET": secret})
        erp = ErpClient(url, key, secret)
        print(f"API user {N.API_USER}: key written to .env")
    load_modules()
    for order, name, fn in sorted(SEED_STEPS, key=lambda s: (s[0], s[1])):
        try:
            fn(erp)
            print(f"seed {order:>3} {name}: ok")
        except ErpError as err:
            sys.exit(f"seed {order:>3} {name}: {err}")
    print(f"ERPNext ready: {url}/desk (Audrey writes as {erp.ping()})")


if __name__ == "__main__":
    main()
