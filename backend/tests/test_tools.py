import tools
from key_pool import KeyPool


def test_is_public_url_blocks_internal_and_odd_schemes():
    for bad in (
        "http://127.0.0.1/",
        "http://localhost:8000/admin",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",   # cloud metadata endpoint
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "not a url",
        "",
    ):
        assert tools.is_public_url(bad) is False, bad


def test_is_public_url_allows_public_ip_literal():
    assert tools.is_public_url("http://8.8.8.8/") is True


def test_read_webpage_refuses_internal_url_without_any_request(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not make a network request")

    monkeypatch.setattr(tools.requests, "get", boom)
    out = tools.read_webpage.invoke({"url": "http://127.0.0.1:8000/secret"})
    assert out.startswith("Could not read")


def test_read_webpage_extracts_and_truncates(monkeypatch):
    html = ("<html><body><article><h1>Title</h1>" + "<p>Some long paragraph of text. </p>" * 600 + "</article></body></html>").encode()
    monkeypatch.setattr(tools, "_download", lambda url: html)
    out = tools.read_webpage.invoke({"url": "https://example.com/a"})
    assert out.startswith("Content of https://example.com/a:")
    assert "[...page truncated...]" in out
    assert len(out) < tools.MAX_PAGE_CHARS + 200


def test_read_webpage_reports_download_errors(monkeypatch):
    def fail(url):
        raise ValueError("unsupported content type: application/pdf")

    monkeypatch.setattr(tools, "_download", fail)
    out = tools.read_webpage.invoke({"url": "https://example.com/a.pdf"})
    assert "unsupported content type" in out


def test_web_search_without_keys_says_how_to_fix(monkeypatch):
    monkeypatch.setattr(tools, "_get_pool", lambda: KeyPool([]))
    assert "TAVILY_API_KEY_1" in tools.web_search.invoke({"query": "anything"})


def test_web_search_formats_results(monkeypatch):
    monkeypatch.setattr(tools, "_get_pool", lambda: KeyPool(["k1"]))
    monkeypatch.setattr(
        tools,
        "_search_with_key",
        lambda key, q, n: [{"title": "T", "url": "https://a.com", "content": "snippet"}],
    )
    out = tools.web_search.invoke({"query": "evs india"})
    assert "- T (https://a.com): snippet" in out


def test_web_search_rotates_to_next_key_on_rate_limit(monkeypatch):
    pool = KeyPool(["k1", "k2"])
    monkeypatch.setattr(tools, "_get_pool", lambda: pool)
    used = []

    def fake(key, q, n):
        used.append(key)
        if key == "k1":
            raise Exception("429 Too Many Requests")
        return [{"title": "T", "url": "https://a.com", "content": "ok"}]

    monkeypatch.setattr(tools, "_search_with_key", fake)
    out = tools.web_search.invoke({"query": "x"})
    assert used == ["k1", "k2"] and "https://a.com" in out
    assert pool.ordered_keys()[0] == "k2"   # k1 is now cooling down


def test_web_search_reports_failure_when_all_keys_fail(monkeypatch):
    monkeypatch.setattr(tools, "_get_pool", lambda: KeyPool(["k1"]))

    def fail(key, q, n):
        raise Exception("network down")

    monkeypatch.setattr(tools, "_search_with_key", fail)
    assert "Search failed" in tools.web_search.invoke({"query": "x"})
