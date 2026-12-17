import os
import sys

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "client"))
)

from enrich_companies import CompanyStatus, evaluate_extraction_status
from impressum import (
    extract_visible_text,
    find_impressum_link,
    normalize_url,
    optimize_impressum_text,
)


def test_normalize_url():
    assert normalize_url("nutrimmun.de") == "https://nutrimmun.de"
    assert (
        normalize_url("https://baroloandchampagne.com")
        == "https://baroloandchampagne.com"
    )
    assert normalize_url("   ") is None
    assert normalize_url(None) is None


def test_find_impressum_link_text_and_href():
    html_text_match = '<html><body><footer><a href="/legal-notice">Impressum</a></footer></body></html>'
    assert (
        find_impressum_link(html_text_match, "https://example.de")
        == "https://example.de/legal-notice"
    )

    html_href_match = (
        '<html><body><a href="../imprint.html">Legal Info</a></body></html>'
    )
    assert (
        find_impressum_link(html_href_match, "https://example.de")
        == "https://example.de/imprint.html"
    )

    html_none = '<html><body><a href="/contact">Kontakt</a></body></html>'
    assert find_impressum_link(html_none, "https://example.de") is None


def test_extract_visible_text_strips_noise():
    html = """
    <html>
      <head><style>.a{color:red}</style><script>alert(1)</script></head>
      <body>
        <nav>Menu Item 1</nav>
        <main><h1>Impressum</h1><p>Muster GmbH</p></main>
        <footer>Footer link</footer>
      </body>
    </html>
    """
    text = extract_visible_text(html)
    assert "Impressum" in text
    assert "Muster GmbH" in text
    assert "alert" not in text
    assert "Menu Item" not in text


def test_token_optimization_sandwich_cut():
    noise_head = "Welcome to our site\n" * 300
    legal_block = (
        "Angaben gemäß § 5 TMG\n"
        "Musterfirma GmbH\n"
        "Hauptstraße 10, 10115 Berlin\n"
        "Handelsregister: HRB 12345 B\n"
        "USt-IdNr.: DE123456789\n"
        "Telefon: +49 30 1234567\n"
        "E-Mail: info@musterfirma.de\n"
    )
    noise_tail = "Random footer text and terms\n" * 400
    full_text = noise_head + legal_block + noise_tail

    optimized, stats = optimize_impressum_text(full_text, max_chars=1500)
    assert stats["after_chars"] < stats["before_chars"]
    assert "Angaben gemäß § 5 TMG" in optimized
    assert "DE123456789" in optimized
    assert optimized.count("Welcome to our site") <= 5


def test_evaluate_extraction_status():
    assert evaluate_extraction_status({}) == CompanyStatus.PARSING_FAILED
    assert (
        evaluate_extraction_status({"company_name": None, "email": None})
        == CompanyStatus.PARSING_FAILED
    )

    incomplete = {
        "company_name": "Test GmbH",
        "postal_address": {
            "city": "Berlin",
            "postcode": None,
            "street": None,
            "house_no": None,
        },
    }
    assert evaluate_extraction_status(incomplete) == CompanyStatus.ADDRESS_INCOMPLETE

    complete = {
        "company_name": "Test GmbH",
        "postal_address": {
            "city": "Berlin",
            "postcode": "10115",
            "street": "Main St",
            "house_no": "1",
        },
    }
    assert evaluate_extraction_status(complete) == CompanyStatus.OK
