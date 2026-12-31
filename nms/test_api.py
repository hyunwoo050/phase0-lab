from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

def test_alarms_endpoint():
    res = client.get("/alarms")
    assert res.status_code == 200
    assert isinstance(res.json(), list)

def test_metrics_endpoint():
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "device_if_in_octets" in res.text
