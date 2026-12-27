from doclens.http.static import serve_ui
from doclens.main import create_app
from doclens.settings import Settings
from tests.support.api import request


def test_ui_routes_do_not_swallow_unknown_api(tmp_path):
    app = create_app(Settings(profile="test"), static_dir=tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>DocLens</html>", encoding="utf-8")
    (tmp_path / "assets" / "test.js").write_text("1")
    serve_ui(app, tmp_path)
    for path in ["/", "/inbox", "/invoices/42", "/orders", "/settings"]:
        response = request(app, "GET", path)
        assert response.status_code == 200 and response.text == "<html>DocLens</html>"
        assert (
            response.headers["cache-control"] == "no-store"
            and "default-src 'self'" in response.headers["content-security-policy"]
        )
    assert request(app, "GET", "/assets/test.js").text == "1"
    for path in [
        "/api/not-real",
        "/api/v1/unknown",
        "/assets/..%2findex.html",
        "/private.txt",
    ]:
        assert request(app, "GET", path).status_code == 404
