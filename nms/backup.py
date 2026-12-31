import os
from datetime import datetime
from netmiko import ConnectHandler

ROUTERS = [
    {"name": "r1", "host": "172.20.20.5"},
    {"name": "r2", "host": "172.20.20.2"},
    {"name": "r3", "host": "172.20.20.3"},
    {"name": "r4", "host": "172.20.20.4"},
]

os.makedirs("backup", exist_ok=True)
ts = datetime.now().strftime("%Y%m%d-%H%M")

for r in ROUTERS:
    conn_info = {
        "device_type": "linux",
        "host": r["host"],
        "username": "root",
        "password": "admin",
    }
    with ConnectHandler(**conn_info) as conn:
        config = conn.send_command("vtysh -c 'show running-config'")

    filepath = f"backup/{r['name']}-{ts}.conf"
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(config)

    print(f"saved {filepath} ({os.path.getsize(filepath)} bytes)")
