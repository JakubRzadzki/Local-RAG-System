import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_rag_system.middleware import OriginCheckMiddleware

ALLOWED = "http://localhost:8080"


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.add_middleware(OriginCheckMiddleware, allowed_origins=[ALLOWED])

    @app.api_route("/thing", methods=["GET", "POST", "DELETE"])
    def thing() -> str:
        return "done"

    return TestClient(app)


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://localhost:9999"])
@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_foreign_origin_cannot_change_data(client: TestClient, method: str, origin: str) -> None:
    response = client.request(method, "/thing", headers={"Origin": origin})
    assert response.status_code == 403


def test_matching_host_is_not_enough(client: TestClient) -> None:
    # DNS rebinding: the attacker's own domain resolves to 127.0.0.1.
    headers = {"Origin": "http://evil.example:8080", "Host": "evil.example:8080"}
    assert client.post("/thing", headers=headers).status_code == 403


def test_the_apps_own_ui_and_scripts_are_accepted(client: TestClient) -> None:
    assert client.post("/thing", headers={"Origin": ALLOWED}).status_code == 200
    assert client.post("/thing").status_code == 200
    assert client.get("/thing", headers={"Origin": "https://evil.example"}).status_code == 200
