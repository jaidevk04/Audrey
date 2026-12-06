"""How Audrey's plant words map to ERPNext names. One place, so every module agrees.

The seed (``scripts/erp_seed.py``) creates exactly these; modules look things up here
instead of spelling ERPNext names themselves.
"""

COMPANY = "Audrey Motors"
ABBR = "AM"


def wh(name: str) -> str:
    """Warehouse name as ERPNext stores it: 'Stores' -> 'Stores - AM'."""
    return f"{name} - {ABBR}"


STORES = wh("Stores")
LINE_SIDE = wh("Line 2 Line-side")      # parts kept at Line 2 stations
REJECTED = wh("Rejected")               # damaged goods at the dock
FINISHED = wh("Finished Goods")
WIP = wh("Work In Progress")

# plant stock item (config/plant.yaml) -> ERPNext Item
ITEMS = {
    "bearing 6205": {"item_code": "BRG-6205", "item_name": "Bearing 6205", "uom": "Box", "group": "Raw Material", "rate": 4200},
    "main seal":    {"item_code": "SEAL-MAIN", "item_name": "Main hydraulic seal", "uom": "Nos", "group": "Raw Material", "rate": 1850},
    "servo motor":  {"item_code": "SERVO-MTR", "item_name": "Servo motor", "uom": "Nos", "group": "Raw Material", "rate": 68000, "serial": True},
    "m8 bolt":      {"item_code": "BOLT-M8", "item_name": "M8 bolt", "uom": "Nos", "group": "Raw Material", "rate": 4},
    "gasket":       {"item_code": "GASKET", "item_name": "Gasket", "uom": "Nos", "group": "Raw Material", "rate": 12},
    "housing cover": {"item_code": "HSG-COVER", "item_name": "Housing cover", "uom": "Nos", "group": "Products", "rate": 340, "sales": True},
    "motorcycle":   {"item_code": "CM-110", "item_name": "Commuter motorcycle CM-110", "uom": "Nos", "group": "Products", "rate": 72000,
                     "sales": True, "serial": True},
}


def item_code(plant_item: str) -> str:
    return ITEMS[plant_item]["item_code"]


SUPPLIERS = ["SKF Distributors", "Sealmax", "Servotek"]
CUSTOMERS = ["Sharma Motors", "Patel Auto Agencies"]

# plant machine / station -> ERPNext Workstation
WORKSTATIONS = {
    "M4": "Moulding Machine 4", "M6": "Moulding Machine 6",
    "L1-S1": "L1 Frame and fork", "L1-S2": "L1 Wheels", "L1-S3": "L1 Brakes", "L1-S4": "L1 Chain and gears", "L1-S5": "L1 Final check",
}

# Audrey's API user, and the ERPNext desk user for each plant person who approves in ERPNext.
API_USER = "audrey@plant.local"


def user(person_id: str) -> str:
    """ERPNext login for a plant person: 'lakshmi' -> 'lakshmi@plant.local'."""
    return f"{person_id}@plant.local"


def person(erp_user: str | None) -> str | None:
    """Plant person for an ERPNext login, or None for Administrator / Audrey / anyone else."""
    if not erp_user or not erp_user.endswith("@plant.local") or erp_user == API_USER:
        return None
    return erp_user.split("@", 1)[0]
