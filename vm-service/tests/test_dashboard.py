from nexora import api


def test_root_returns_clear_404_when_dashboard_bundle_is_missing(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "dashboard_dir", tmp_path / "missing-dashboard")

    response = client.get("/")

    assert response.status_code == 404
    assert response.json()["detail"].startswith("Dashboard assets are not built")
