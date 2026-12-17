import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

from magento_cart_agent import (
    _canonical_host,
    _hosts_match,
    load_urls,
    normalize_url,
    parse_proxy_config,
    resolve_llm,
)


def test_normalize_url():
    assert normalize_url("rupp-onlineshop.de") == "https://rupp-onlineshop.de"
    assert normalize_url("https://samenfest.de") == "https://samenfest.de"


def test_load_urls_ignores_comments_and_blanks(tmp_path):
    f = tmp_path / "urls.txt"
    f.write_text(
        "# comment\n\nrupp-onlineshop.de\n  https://semilac.de  \n", encoding="utf-8"
    )
    assert load_urls(f) == ["https://rupp-onlineshop.de", "https://semilac.de"]


def test_host_scoping_prevents_stale_cart_leak():
    assert _canonical_host("https://rupp-onlineshop.de") == "rupp-onlineshop.de"
    assert (
        _hosts_match("https://rupp-onlineshop.de", "https://rupp-onlineshop.de") is True
    )
    assert _hosts_match("https://senso-care.de", "https://senso-care.de") is True
    assert _hosts_match("https://samenfest.de", "https://rupp-onlineshop.de") is False


def test_parse_proxy_config():
    cfg = parse_proxy_config("http://user1:pass2@127.0.0.1:8080")
    assert cfg == {
        "server": "http://127.0.0.1:8080",
        "username": "user1",
        "password": "pass2",
    }
    assert parse_proxy_config(None) is None


def test_resolve_llm_deepseek_prefix(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-123")
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    assert resolve_llm("auto", None, None) == "deepseek:deepseek-chat"
    assert resolve_llm("deepseek", "deepseek-flash", None) == "deepseek:deepseek-flash"
