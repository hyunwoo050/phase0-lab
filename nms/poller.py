import argparse
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pysnmp.hlapi import (
    SnmpEngine, CommunityData, UdpTransportTarget,
    ContextData, ObjectType, ObjectIdentity, getCmd
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s poller %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

DB_PATH = "devices.db"

def init_db(conn):
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS if_stat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id INTEGER NOT NULL REFERENCES device(id) ON DELETE CASCADE,
            if_index INTEGER NOT NULL,
            ifname TEXT NOT NULL,
            oper_status INTEGER NOT NULL,
            in_octets INTEGER NOT NULL,
            collected_at TEXT NOT NULL
        )
    """)
    conn.commit()

def fetch_snmp(ip, community="public", if_index=2):
    iterator = getCmd(
        SnmpEngine(),
        CommunityData(community, mpModel=1),  # SNMP v2c
        UdpTransportTarget((ip, 161), timeout=1.0, retries=1),
        ContextData(),
        ObjectType(ObjectIdentity("IF-MIB", "ifDescr", if_index)),
        ObjectType(ObjectIdentity("IF-MIB", "ifOperStatus", if_index)),
        ObjectType(ObjectIdentity("IF-MIB", "ifHCInOctets", if_index)),
    )
    errorIndication, errorStatus, errorIndex, varBinds = next(iterator)

    if errorIndication:
        raise TimeoutError(str(errorIndication))
    elif errorStatus:
        raise RuntimeError(f"{errorStatus.prettyPrint()} at {errorIndex}")

    return {
        "ifname": str(varBinds[0][1]),
        "oper_status": int(varBinds[1][1]),
        "in_octets": int(varBinds[2][1]),
    }

def poll_once(conn):
    start_time = time.time()
    devices = conn.execute("SELECT id, name, mgmt_ip FROM device").fetchall()
    logging.info(f"poll start devices={len(devices)}")

    ok_cnt, fail_cnt = 0, 0
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for dev_id, name, mgmt_ip in devices:
        # interface 테이블에 등록된 인덱스가 있으면 사용, 없으면 기본 2번(eth0) 조회
        rows = conn.execute(
            "SELECT if_index FROM interface WHERE device_id = ?", (dev_id,)
        ).fetchall()
        if_indices = [r[0] for r in rows] if rows else [2]

        try:
            for idx in if_indices:
                data = fetch_snmp(mgmt_ip, "public", idx)
                conn.execute(
                    """
                    INSERT INTO if_stat (device_id, if_index, ifname, oper_status, in_octets, collected_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (dev_id, idx, data["ifname"], data["oper_status"], data["in_octets"], now_iso)
                )
                conn.commit()
                logging.info(
                    f"stored device={name} ifname={data['ifname']} in_octets={data['in_octets']}"
                )
            ok_cnt += 1
        except Exception as e:
            reason = "timeout" if "timeout" in str(e).lower() or "no snmp response" in str(e).lower() else str(e)
            logging.warning(f"poll failed device={name} reason={reason}")
            fail_cnt += 1

    elapsed = time.time() - start_time
    logging.info(f"poll done ok={ok_cnt} fail={fail_cnt} elapsed={elapsed:.1f}s")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Run single poll cycle")
    parser.add_argument("--interval", type=int, default=30, help="Poll interval in seconds")
    args = parser.parse_args()

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    if args.once:
        poll_once(conn)
    else:
        while True:
            poll_once(conn)
            time.sleep(args.interval)
