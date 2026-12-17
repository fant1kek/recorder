import argparse
import json
import logging
import os
import time
from enum import IntEnum
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor
import requests

from impressum import (
    DEFAULT_HEADERS,
    extract_visible_text,
    extract_with_deepseek,
    find_impressum_link,
    normalize_url,
    optimize_impressum_text,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


class CompanyStatus(IntEnum):
    OK = 0
    NO_IMPRESSUM_LINK_FOUND = 1
    PARSING_FAILED = 2
    ADDRESS_INCOMPLETE = 3
    ERROR = 4
    NO_WEBSITE = 5


def get_db_connection():
    try:
        return psycopg2.connect(
            host=os.environ.get("DB_HOST", "127.0.0.1"),
            port=os.environ.get("DB_PORT", "5432"),
            dbname=os.environ.get("DB_NAME", "videos"),
            user=os.environ.get("DB_USER", "video_user"),
            password=os.environ.get("DB_PASSWORD", "video_pass"),
            options="-c lc_messages=C",
        )
    except UnicodeDecodeError as err:
        raw_msg = err.object.decode("cp1251", errors="replace")
        raise RuntimeError(f"PostgreSQL connection error: {raw_msg}") from None


def evaluate_extraction_status(extracted: Optional[Dict[str, Any]]) -> CompanyStatus:
    if not extracted or not isinstance(extracted, dict):
        return CompanyStatus.PARSING_FAILED

    addr = extracted.get("postal_address")
    if not isinstance(addr, dict):
        addr = {}

    top_fields = [
        extracted.get("company_name"),
        extracted.get("handelsregister"),
        extracted.get("vat_number"),
        extracted.get("phone"),
        extracted.get("email"),
        extracted.get("responsible_person"),
    ]
    addr_fields = [
        addr.get("street"),
        addr.get("house_no"),
        addr.get("postcode"),
        addr.get("city"),
        addr.get("country"),
    ]

    any_detected = any(bool(v and str(v).strip()) for v in (top_fields + addr_fields))
    if not any_detected:
        return CompanyStatus.PARSING_FAILED

    required_addr = [
        addr.get("postcode"),
        addr.get("city"),
        addr.get("street"),
        addr.get("house_no"),
    ]
    if not all(bool(v and str(v).strip()) for v in required_addr):
        return CompanyStatus.ADDRESS_INCOMPLETE

    return CompanyStatus.OK


def format_postal_address(addr: Any) -> Optional[str]:
    if not isinstance(addr, dict):
        return None
    street_part = " ".join(
        p for p in [addr.get("street"), addr.get("house_no")] if p
    ).strip()
    city_part = " ".join(
        p for p in [addr.get("postcode"), addr.get("city")] if p
    ).strip()
    country_part = (addr.get("country") or "").strip()
    parts = [p for p in [street_part, city_part, country_part] if p]
    return ", ".join(parts) if parts else None


def update_company_status_only(company_id: int, status: CompanyStatus):
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE companies SET status = %s, updated_at = NOW() WHERE id = %s;",
                    (int(status), company_id),
                )
    finally:
        conn.close()


def save_enrichment_result(
    company_row: Dict[str, Any],
    impressum_url: str,
    extracted: Dict[str, Any],
    status: CompanyStatus,
):
    legal_name = extracted.get("company_name") or company_row["company_name"]
    postal_address = format_postal_address(extracted.get("postal_address"))

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE companies SET
                        status = %s,
                        impressum_url = %s,
                        legal_name = %s,
                        postal_address = %s,
                        handelsregister = %s,
                        vat_number = %s,
                        phone = %s,
                        email = %s,
                        responsible_person = %s,
                        raw_json = %s::jsonb,
                        updated_at = NOW()
                    WHERE id = %s;
                    """,
                    (
                        int(status),
                        impressum_url,
                        legal_name,
                        postal_address,
                        extracted.get("handelsregister"),
                        extracted.get("vat_number"),
                        extracted.get("phone"),
                        extracted.get("email"),
                        extracted.get("responsible_person"),
                        json.dumps(extracted, ensure_ascii=False),
                        company_row["id"],
                    ),
                )
    finally:
        conn.close()


def fetch_target_companies(
    company_name: Optional[str] = None,
    limit: Optional[int] = None,
    status_filter: Optional[int] = None,
):
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            conditions: List[str] = []
            params: List[Any] = []

            if company_name:
                conditions.append("company_name = %s")
                params.append(company_name)
            elif status_filter is not None:
                conditions.append("status = %s")
                params.append(status_filter)
            else:
                conditions.append("(status IS NULL OR status <> %s)")
                params.append(int(CompanyStatus.OK))

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            limit_clause = "LIMIT %s" if limit is not None else ""
            if limit is not None:
                params.append(limit)

            query = f"SELECT * FROM companies {where_clause} ORDER BY id ASC {limit_clause};"
            cur.execute(query, params)
            return cur.fetchall()
    finally:
        conn.close()


def process_single_company(row: Dict[str, Any]):
    cid = row["id"]
    cname = row["company_name"]
    home_url = normalize_url(row.get("web"))

    if not home_url:
        logger.info("[%s] Empty website -> %s", cname, CompanyStatus.NO_WEBSITE.name)
        update_company_status_only(cid, CompanyStatus.NO_WEBSITE)
        return

    try:
        home_resp = requests.get(home_url, headers=DEFAULT_HEADERS, timeout=20)
        home_resp.raise_for_status()
        impressum_url = find_impressum_link(home_resp.text, home_resp.url)

        if not impressum_url:
            logger.info(
                "[%s] No Impressum link on %s -> %s",
                cname,
                home_resp.url,
                CompanyStatus.NO_IMPRESSUM_LINK_FOUND.name,
            )
            update_company_status_only(cid, CompanyStatus.NO_IMPRESSUM_LINK_FOUND)
            return

        time.sleep(0.5)
        imp_resp = requests.get(impressum_url, headers=DEFAULT_HEADERS, timeout=20)
        imp_resp.raise_for_status()
        resolved_imp_url = imp_resp.url

        visible_text = extract_visible_text(imp_resp.text)
        optimized_text, stats = optimize_impressum_text(visible_text)
        logger.info(
            "[%s] Token optimization: %d -> %d chars (~%d -> ~%d tokens)",
            cname,
            stats["before_chars"],
            stats["after_chars"],
            stats["before_tokens"],
            stats["after_tokens"],
        )

        extracted = extract_with_deepseek(optimized_text)
        final_status = evaluate_extraction_status(extracted)
        save_enrichment_result(row, resolved_imp_url, extracted, final_status)
        logger.info(
            "[%s] Completed with status %d (%s)",
            cname,
            int(final_status),
            final_status.name,
        )

    except Exception as err:
        logger.error(
            "[%s] Transport/API error: %s -> %s", cname, err, CompanyStatus.ERROR.name
        )
        update_company_status_only(cid, CompanyStatus.ERROR)


def main():
    parser = argparse.ArgumentParser(
        description="Enrich company data from Impressum using DeepSeek API."
    )
    parser.add_argument(
        "--company", default=None, help="Process only a specific company name"
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Maximum number of rows to process"
    )
    parser.add_argument(
        "--status",
        type=int,
        default=None,
        help="Process only rows with this status code",
    )
    args = parser.parse_args()

    rows = fetch_target_companies(
        company_name=args.company, limit=args.limit, status_filter=args.status
    )
    logger.info("Found %d companies to process.", len(rows))

    for row in rows:
        process_single_company(row)


if __name__ == "__main__":
    main()
