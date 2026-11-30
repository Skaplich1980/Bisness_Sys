"""Смоук-тест эндпоинта /health."""

from fastapi.testclient import TestClient

from app.main import app


def test_health() -> None:
    """/health возвращает 200 и ожидаемое тело ответа."""
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
