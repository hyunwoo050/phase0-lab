import datetime
import logging
from typing import Optional
import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Alarm, Base, Device, Interface, engine, get_session

Base.metadata.create_all(engine)
from sqlalchemy import text as _text
with engine.begin() as _conn:
    _conn.execute(_text("""
        CREATE TABLE IF NOT EXISTS if_stat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id INTEGER NOT NULL REFERENCES device(id) ON DELETE CASCADE,
            if_index INTEGER NOT NULL,
            ifname TEXT NOT NULL,
            oper_status INTEGER NOT NULL,
            in_octets INTEGER NOT NULL,
            collected_at TEXT NOT NULL
        )
    """))

app = FastAPI(title="Device Manager")
log = logging.getLogger("api")

# --- JWT 보안 설정 및 테스트용 계정 ---
SECRET = "change-me-in-production"
bearer = HTTPBearer()

USERS = {
    "admin": {"password": "admin123", "role": "admin"},
    "viewer": {"password": "viewer123", "role": "viewer"},
}

def make_token(username: str, role: str) -> str:
    exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    return jwt.encode({"sub": username, "role": role, "exp": exp}, SECRET, algorithm="HS256")

def current_user(cred: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    try:
        return jwt.decode(cred.credentials, SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired token")

def require_admin(user: dict = Depends(current_user)) -> dict:
    if user.get("role") != "admin":
        log.warning("forbidden user=%s role=%s", user.get("sub"), user.get("role"))
        raise HTTPException(status_code=403, detail="admin role required")
    return user

# --- Pydantic 스키마 ---
class LoginIn(BaseModel):
    username: str
    password: str

class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    mgmt_ip: str = Field(min_length=1, max_length=45)
    vendor: str = "unknown"

class DeviceOut(DeviceIn):
    id: int
    model_config = ConfigDict(from_attributes=True)

class InterfaceIn(BaseModel):
    if_index: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=32)
    admin_up: int = Field(default=1, ge=0, le=1)

class InterfaceOut(InterfaceIn):
    id: int
    device_id: int
    model_config = ConfigDict(from_attributes=True)

class AlarmIn(BaseModel):
    device_id: int = 1
    severity: str = "critical"
    message: str

class AlarmOut(BaseModel):
    id: int
    device_id: int
    severity: str
    message: str
    raised_at: str
    cleared_at: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)

# --- 인증(로그인) 엔드포인트 ---
@app.post("/login")
def login(body: LoginIn):
    user = USERS.get(body.username)
    if not user or user["password"] != body.password:
        raise HTTPException(status_code=401, detail="invalid credentials")
    return {"access_token": make_token(body.username, user["role"]), "token_type": "bearer"}

# --- 장비(Device) CRUD 엔드포인트 ---
@app.get("/devices", response_model=list[DeviceOut])
def list_devices(db: Session = Depends(get_session)):
    return db.scalars(select(Device)).all()

@app.post("/devices", response_model=DeviceOut, status_code=200)
def create_device(
    body: DeviceIn,
    db: Session = Depends(get_session),
    user: dict = Depends(require_admin),
):
    dev = Device(**body.model_dump())
    db.add(dev)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="device name already exists")
    db.refresh(dev)
    return dev

@app.get("/devices/{device_id}", response_model=DeviceOut)
def get_device(device_id: int, db: Session = Depends(get_session)):
    dev = db.get(Device, device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    return dev

@app.delete("/devices/{device_id}", status_code=204)
def delete_device(
    device_id: int,
    db: Session = Depends(get_session),
    user: dict = Depends(require_admin),
):
    dev = db.get(Device, device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    log.info("delete device id=%d by=%s", device_id, user["sub"])
    db.delete(dev)
    db.commit()

# --- 인터페이스(Interface) 엔드포인트 ---
@app.get("/devices/{device_id}/interfaces", response_model=list[InterfaceOut])
def list_interfaces(device_id: int, db: Session = Depends(get_session)):
    dev = db.get(Device, device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    return dev.interfaces

@app.post("/devices/{device_id}/interfaces", response_model=InterfaceOut, status_code=201)
def create_interface(
    device_id: int,
    body: InterfaceIn,
    db: Session = Depends(get_session),
    user: dict = Depends(require_admin),
):
    dev = db.get(Device, device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    iface = Interface(device_id=device_id, **body.model_dump())
    db.add(iface)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="interface index already exists on this device")
    db.refresh(iface)
    return iface

# --- 알람(Alarm) 엔드포인트 ---
@app.get("/alarms", response_model=list[AlarmOut])
def list_alarms(db: Session = Depends(get_session)):
    return db.scalars(select(Alarm)).all()

@app.post("/alarms", response_model=AlarmOut, status_code=201)
def create_alarm(body: AlarmIn, db: Session = Depends(get_session)):
    now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    alarm = Alarm(
        device_id=body.device_id,
        severity=body.severity,
        message=body.message,
        raised_at=now_str,
    )
    db.add(alarm)
    db.commit()
    db.refresh(alarm)
    return alarm

# --- Prometheus /metrics 엔드포인트 ---
from fastapi.responses import PlainTextResponse
from sqlalchemy import text

@app.get("/metrics", response_class=PlainTextResponse)
def metrics(db: Session = Depends(get_session)):
    lines = [
        "# HELP device_if_in_octets Total incoming octets on interface",
        "# TYPE device_if_in_octets counter",
        "# HELP device_if_oper_status Interface operational status (1=up, 2=down)",
        "# TYPE device_if_oper_status gauge",
    ]
    rows = db.execute(text("""
        SELECT d.name, s.ifname, s.in_octets, s.oper_status
        FROM if_stat s
        JOIN device d ON s.device_id = d.id
        WHERE s.id IN (
            SELECT MAX(id) FROM if_stat GROUP BY device_id, if_index
        )
    """)).fetchall()

    for dev_name, ifname, in_octets, oper_status in rows:
        lines.append(f'device_if_in_octets{{device="{dev_name}",ifname="{ifname}"}} {float(in_octets)}')
        lines.append(f'device_if_oper_status{{device="{dev_name}",ifname="{ifname}"}} {int(oper_status)}')

    return "\n".join(lines) + "\n"
