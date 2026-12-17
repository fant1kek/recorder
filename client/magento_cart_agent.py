from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

try:
    from browser_use import Agent, Browser, Tools
except ImportError as exc:
    raise SystemExit(
        "browser-use==1.0.6 is required. Install dependencies via: pip install -r requirements.txt"
    ) from exc


# ---------------------------------------------------------------------------
# Module-level state shared with the Browser-Use 1.0 custom tool
# ---------------------------------------------------------------------------
_CDP_URL: str = "http://127.0.0.1:9222"
_CURRENT_URL: str = ""

STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['de-DE', 'de', 'en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', {
    get: () => [
        { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer' },
        { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai' },
        { name: 'Native Client', filename: 'internal-nacl-plugin' }
    ]
});
window.chrome = window.chrome || { runtime: {} };
"""


# ---------------------------------------------------------------------------
# 1. URL & Host helpers
# ---------------------------------------------------------------------------
def normalize_url(url: str) -> str:
    cleaned = url.strip()
    return cleaned if "://" in cleaned else f"https://{cleaned}"


def load_urls(file_path: Path) -> list[str]:
    if not file_path.exists():
        raise FileNotFoundError(f"URLs file not found: {file_path}")

    urls: list[str] = []
    for raw_line in file_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(normalize_url(line))
    return urls


def _canonical_host(url_or_host: str) -> str:
    if not url_or_host:
        return ""
    parsed = urlparse(url_or_host if "://" in url_or_host else f"https://{url_or_host}")
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _hosts_match(page_url: str, target_url: str) -> bool:
    page_host = _canonical_host(page_url)
    target_host = _canonical_host(target_url)
    if not page_host or not target_host:
        return False
    return page_host == target_host or page_host.endswith(f".{target_host}")


def _sanitize_domain(url: str) -> str:
    host = _canonical_host(url) or "unknown"
    return re.sub(r"[^a-zA-Z0-9.-]+", "_", host)


# ---------------------------------------------------------------------------
# 2. Independent CDP inspection (Cart, Platform, Cloudflare, Screenshot)
# ---------------------------------------------------------------------------
async def read_scoped_magento_cart(cdp_url: str, target_url: str) -> dict[str, Any]:
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(cdp_url)
        try:
            matching_pages: list[Page] = []
            for ctx in browser.contexts:
                for page in ctx.pages:
                    if _hosts_match(page.url, target_url):
                        matching_pages.append(page)

            if not matching_pages:
                return {
                    "in_cart": False,
                    "found": False,
                    "summary_count": 0,
                    "items_count": 0,
                    "subtotal": None,
                    "reason": "no_matching_tab_for_host",
                }

            # Check most recently opened/active tab for this host first
            last_result: dict[str, Any] = {
                "in_cart": False,
                "found": False,
                "summary_count": 0,
                "items_count": 0,
                "subtotal": None,
            }
            for page in reversed(matching_pages):
                try:
                    raw_eval = await page.evaluate(
                        """() => {
                            try {
                                const raw = window.localStorage.getItem('mage-cache-storage');
                                if (raw == null) return { found: false };
                                const data = JSON.parse(raw);
                                return {
                                    found: true,
                                    cart: (data && typeof data.cart === 'object') ? data.cart : null
                                };
                            } catch (e) {
                                return { found: false, error: String(e) };
                            }
                        }"""
                    )
                except Exception as eval_err:
                    last_result["error"] = str(eval_err)
                    continue

                if not raw_eval or not raw_eval.get("found"):
                    continue

                cart = raw_eval.get("cart") or {}
                summary_count = int(cart.get("summary_count") or 0)
                items = cart.get("items") or []
                items_count = len(items) if isinstance(items, list) else 0
                subtotal = cart.get("subtotalAmount") or cart.get("subtotal")
                in_cart = summary_count > 0 or items_count > 0

                normalized = {
                    "in_cart": in_cart,
                    "found": True,
                    "summary_count": summary_count,
                    "items_count": items_count,
                    "subtotal": subtotal,
                    "page_url": page.url,
                }
                if in_cart:
                    return normalized
                last_result = normalized

            return last_result
        finally:
            await browser.close()


async def inspect_site_diagnostics(cdp_url: str, target_url: str) -> dict[str, Any]:
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(cdp_url)
        try:
            matching_pages: list[Page] = []
            for ctx in browser.contexts:
                for page in ctx.pages:
                    if _hosts_match(page.url, target_url):
                        matching_pages.append(page)

            if not matching_pages:
                return {
                    "cloudflare": False,
                    "cf_markers": [],
                    "platform": "unknown",
                    "last_url": target_url,
                }

            page = matching_pages[-1]
            cf_markers: list[str] = []

            # 1. Cookie check for Cloudflare
            try:
                cookies = await page.context.cookies([page.url])
                for c in cookies:
                    if c.get("name") in {"__cf_bm", "cf_clearance"}:
                        cf_markers.append(f"cookie:{c['name']}")
            except Exception:
                pass

            # 2. DOM / JS / Title inspection
            dom_info = await page.evaluate(
                r"""() => {
                    const title = document.title || '';
                    const html = (document.documentElement ? document.documentElement.innerHTML : '').slice(0, 120000);
                    const hasCfForm = Boolean(
                        document.querySelector('#challenge-form, #challenge-running, .cf-browser-verification, iframe[src*="https://cloudflare.com"]')
                    );
                    const hasMageStorage = window.localStorage.getItem('mage-cache-storage') !== null;
                    const isMagento = hasMageStorage
                        || Boolean(window.Mage)
                        || new RegExp('Magento_|mage/cookies|static/version\\d+/frontend', 'i').test(html);

                    const isShopify = Boolean(window.Shopify)
                        || new RegExp('cdn\\.shopify\\.com|Shopify\\.theme|Powered by Shopify', 'i').test(html)
                        || Object.keys(window.localStorage).some(k => k.toLowerCase().startsWith('shopify'));

                    const isWooCommerce = new RegExp('/wp-content/|/wp-json/|woocommerce', 'i').test(html);
                    const isShopware = Boolean(window.shopware)
                        || new RegExp('shopware|sw-cms|Shopware', 'i').test(html);
                    const isJtl = new RegExp('jtl-|JTL-Shop', 'i').test(html);

                    return {
                        title,
                        hasCfForm,
                        isMagento,
                        isShopify,
                        isWooCommerce,
                        isShopware,
                        isJtl
                    };
                }"""
            )

            title_lower = (dom_info.get("title") or "").lower()
            if "just a moment" in title_lower:
                cf_markers.append("title:Just a moment...")
            if "attention required" in title_lower and "cloudflare" in title_lower:
                cf_markers.append("title:Attention Required: Cloudflare")
            if dom_info.get("hasCfForm"):
                cf_markers.append("dom:#challenge-form/#challenge-running")

            active_cf_block = any(
                m.startswith(("title:", "dom:", "http:403")) for m in cf_markers
            )

            if dom_info.get("isMagento"):
                platform = "Magento"
            elif dom_info.get("isShopify"):
                platform = "Shopify"
            elif dom_info.get("isWooCommerce"):
                platform = "WooCommerce"
            elif dom_info.get("isShopware"):
                platform = "Shopware"
            elif dom_info.get("isJtl"):
                platform = "JTL"
            else:
                platform = "unknown"

            return {
                "cloudflare": active_cf_block,
                "cf_markers": cf_markers,
                "platform": platform,
                "last_url": page.url,
            }
        finally:
            await browser.close()


async def capture_checkout_screenshot(
    cdp_url: str,
    target_url: str,
    output_path: Path,
) -> str | None:
    checkout_keywords = ("checkout", "onepage", "kasse", "cassa")
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(cdp_url)
        try:
            host_pages: list[Page] = []
            for ctx in browser.contexts:
                for page in ctx.pages:
                    if _hosts_match(page.url, target_url):
                        host_pages.append(page)

            if not host_pages:
                return None

            chosen_page = host_pages[-1]
            for page in reversed(host_pages):
                url_lower = page.url.lower()
                if any(kw in url_lower for kw in checkout_keywords):
                    chosen_page = page
                    break

            output_path.parent.mkdir(parents=True, exist_ok=True)
            await chosen_page.bring_to_front()
            await chosen_page.wait_for_timeout(800)
            await chosen_page.screenshot(path=str(output_path), full_page=False)
            return str(output_path)
        finally:
            await browser.close()


# ---------------------------------------------------------------------------
# 3. Custom Browser-Use 1.0 Tool (no injected page handle)
# ---------------------------------------------------------------------------
tools = Tools()


@tools.action(
    "Verify the Magento shopping cart. Reads the 'mage-cache-storage' key from the current "
    "page's localStorage and reports whether an item is actually in the cart. Call this tool "
    "after clicking 'Add to Cart' to confirm the item landed in the cart. Returns JSON with "
    "'in_cart', 'summary_count', 'items_count', 'subtotal'."
)
async def verify_magento_cart() -> str:
    result = await read_scoped_magento_cart(_CDP_URL, _CURRENT_URL)
    return json.dumps(result, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. Task Prompt (the agent's sole instruction — zero URL-type branching in code)
# ---------------------------------------------------------------------------
def build_task_prompt(target_url: str) -> str:
    return f"""
Open and process the online shop at: {target_url}

Follow these steps strictly in order:

1. **Detect & inspect**:
   - First navigate to {target_url} if you are not already on it.
   - Determine what e-commerce platform the shop runs on (Magento vs Shopify / WooCommerce / Shopware / JTL / other) and check whether Cloudflare is blocking the site ("Just a moment...", "Attention Required: Cloudflare", CAPTCHA challenge, or HTTP 403).
   - Determine what type of page you landed on (homepage, category grid, product page, search results, CMS page, cart, or error page). Look at the actual page content — do not assume.
   - If Cloudflare blocks access with a challenge or CAPTCHA, immediately report "blocked by Cloudflare" along with the visible marker and finish. Do NOT retry endlessly.

2. **Overlays**:
   - Dismiss any cookie banners, consent managers (Usercentrics, CookieFirst, eRecht24, Cookiebot, etc.), newsletter popups, age/region gates, or chat widgets that may cover buttons.
   - Note: Many consent managers render inside a custom element's `shadowRoot` (e.g., `usercentrics-root`, `cookie-consent-banner`). Check both the main document and any open `shadowRoot`s in a single pass.
   - Prefer clicking "Accept all" / "Alle akzeptieren" / "Alles akzeptieren" (any clean dismissal method is fine).
   - Re-check for overlays after every page navigation. If an unsolvable hard CAPTCHA or mandatory login wall blocks progress, report it as a blocker and finish.

3. **Add to cart**:
   - If you are on a product detail page, select any required product options (size, color swatches, variant dropdowns, etc.) if the "Add to Cart" button is disabled or requires a selection, then click "Add to Cart" / "In den Warenkorb".
   - If you are on a homepage, category grid, or listing, open an in-stock product page first (or click "Add to Cart" if it leads directly to adding a simple product), select required options if any, and add the product to the cart.

4. **Verify**:
   - Call `verify_magento_cart` as a **tool / function call, not as Python code** (never call it inside a Python code block).
   - Only proceed to checkout after `verify_magento_cart` returns `"in_cart": true`.
   - If the shop is NOT Magento (e.g., Shopify, WooCommerce, Shopware, JTL), `verify_magento_cart` will legitimately return `"in_cart": false` because `mage-cache-storage` does not exist on non-Magento platforms — in that case, report the detected shop platform clearly and finish instead of trying to fabricate a Magento cart.

5. **Checkout**:
   - Once `verify_magento_cart` confirms `"in_cart": true`, open the cart / mini-cart and click "Proceed to Checkout" / "Zur Kasse" / "Checkout" / "Kasse".
   - Reach the checkout step that displays the delivery / shipping address form (fields such as email, first/last name, street, postal code / ZIP, city, country, phone).
   - **Do NOT fill out or submit the form.** Scroll the delivery/shipping address form into view, leave the browser on that page, and then finish with a clear summary of the platform, product added, and checkout URL.
""".strip()


# ---------------------------------------------------------------------------
# 5. Browser Launcher & CDP Readiness
# ---------------------------------------------------------------------------
def wait_for_cdp_ready(cdp_url: str, timeout_sec: float = 20.0) -> dict[str, Any]:
    version_url = f"{cdp_url.rstrip('/')}/json/version"
    deadline = time.monotonic() + timeout_sec
    last_err: Exception | None = None

    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(version_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            json.JSONDecodeError,
        ) as err:
            last_err = err
            time.sleep(0.25)

    raise RuntimeError(
        f"CDP endpoint {version_url} did not become ready within {timeout_sec}s: {last_err}"
    )


def parse_proxy_config(proxy_str: str | None) -> dict[str, str] | None:
    if not proxy_str:
        return None
    parsed = urlparse(proxy_str if "://" in proxy_str else f"http://{proxy_str}")
    server = f"{parsed.scheme}://{parsed.hostname}"
    if parsed.port:
        server += f":{parsed.port}"
    cfg: dict[str, str] = {"server": server}
    if parsed.username:
        cfg["username"] = parsed.username
    if parsed.password:
        cfg["password"] = parsed.password
    return cfg


def resolve_llm(
    provider: str, model_override: str | None, api_key_override: str | None
) -> str:
    if api_key_override:
        os.environ["DEEPSEEK_API_KEY"] = api_key_override

    chosen_provider = provider.lower()
    if chosen_provider == "auto":
        if os.getenv("DEEPSEEK_API_KEY"):
            chosen_provider = "deepseek"
        elif os.getenv("OPENAI_API_KEY"):
            chosen_provider = "openai"
        elif os.getenv("ANTHROPIC_API_KEY"):
            chosen_provider = "anthropic"
        elif os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"):
            chosen_provider = "google"
        else:
            raise RuntimeError(
                "No LLM API key found. Set DEEPSEEK_API_KEY in .env or pass --api-key."
            )

    if chosen_provider == "deepseek":
        if not os.getenv("DEEPSEEK_API_KEY"):
            raise RuntimeError("DEEPSEEK_API_KEY is missing.")
        model_name = model_override or os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"
        return (
            model_name
            if model_name.startswith("deepseek:")
            else f"deepseek:{model_name}"
        )

    if chosen_provider == "openai":
        model_name = model_override or "gpt-4o-mini"
        return (
            model_name if model_name.startswith("openai:") else f"openai:{model_name}"
        )

    if chosen_provider == "anthropic":
        model_name = model_override or "claude-3-5-sonnet-latest"
        return (
            model_name
            if model_name.startswith("anthropic:")
            else f"anthropic:{model_name}"
        )

    if chosen_provider == "google":
        model_name = model_override or "gemini-2.0-flash"
        return (
            model_name
            if model_name.startswith("google-gla:")
            else f"google-gla:{model_name}"
        )

    raise ValueError(f"Unsupported --llm provider: {provider}")


# ---------------------------------------------------------------------------
# 6. Orchestration Loop
# ---------------------------------------------------------------------------
async def run_pipeline(args: argparse.Namespace) -> list[dict[str, Any]]:
    global _CDP_URL, _CURRENT_URL

    urls = load_urls(Path(args.urls))
    if not urls:
        print("No valid URLs found in input file.")
        return []

    llm_spec = resolve_llm(args.llm, args.model, args.api_key)
    cdp_port = args.cdp_port
    _CDP_URL = f"http://127.0.0.1:{cdp_port}"

    screenshot_dir = Path(args.screenshot_dir)
    output_json_path = Path(args.output)

    temp_profile_dir: str | None = None
    if args.profile_dir:
        user_data_dir = str(Path(args.profile_dir).resolve())
        Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    else:
        temp_profile_dir = tempfile.mkdtemp(prefix="magento_cdp_profile_")
        user_data_dir = temp_profile_dir

    chromium_args = [
        f"--remote-debugging-port={cdp_port}",
        "--remote-allow-origins=*",
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
    ]

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": user_data_dir,
        "headless": args.headless,
        "args": chromium_args,
        "viewport": {"width": 1440, "height": 900},
        "locale": "de-DE",
    }
    if args.channel:
        launch_kwargs["channel"] = args.channel
    if args.executable_path:
        launch_kwargs["executable_path"] = args.executable_path
    if args.user_agent:
        launch_kwargs["user_agent"] = args.user_agent

    proxy_cfg = parse_proxy_config(args.proxy)
    if proxy_cfg:
        launch_kwargs["proxy"] = proxy_cfg

    pw: Playwright | None = None
    context: BrowserContext | None = None
    bu_browser: Browser | None = None
    results: list[dict[str, Any]] = []

    try:
        pw = await async_playwright().start()
        print(
            f"[Launcher] Starting Chromium persistent context on CDP port {cdp_port}..."
        )
        context = await pw.chromium.launch_persistent_context(**launch_kwargs)

        if args.stealth_js:
            await context.add_init_script(STEALTH_INIT_SCRIPT)

        if args.cookies:
            cookie_file = Path(args.cookies)
            if cookie_file.exists():
                loaded_cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
                if isinstance(loaded_cookies, list) and loaded_cookies:
                    await context.add_cookies(loaded_cookies)
                    print(
                        f"[Launcher] Loaded {len(loaded_cookies)} cookies from {cookie_file}"
                    )

        version_info = wait_for_cdp_ready(_CDP_URL, timeout_sec=20.0)
        print(
            f"[CDP Bridge] Ready: {version_info.get('Browser', 'Chromium')} at {_CDP_URL}"
        )

        bu_browser = Browser(cdp_url=_CDP_URL, keep_alive=True)

        for idx, url in enumerate(urls, start=1):
            _CURRENT_URL = url
            domain_slug = _sanitize_domain(url)
            print(f"\n[{idx}/{len(urls)}] Processing: {url}")

            page = await context.new_page()
            http_status: int | None = None
            cf_header_detected = False

            try:
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=35000
                )
                if response is not None:
                    http_status = response.status
                    server_hdr = (response.headers.get("server") or "").lower()
                    if http_status == 403 and "cloudflare" in server_hdr:
                        cf_header_detected = True
                await page.wait_for_timeout(1500)
            except Exception as nav_err:
                print(f"  [Nav Warning] Initial navigation error for {url}: {nav_err}")

            pre_diag = await inspect_site_diagnostics(_CDP_URL, url)
            if cf_header_detected:
                pre_diag["cloudflare"] = True
                pre_diag["cf_markers"].append("http:403+server:cloudflare")

            if pre_diag["cloudflare"]:
                print(
                    f"  [Blocked] Cloudflare detected ({', '.join(pre_diag['cf_markers'])}). Skipping agent."
                )
                results.append(
                    {
                        "url": url,
                        "platform": pre_diag["platform"],
                        "cloudflare": True,
                        "cf_markers": pre_diag["cf_markers"],
                        "status": "blocked_by_cloudflare",
                        "agent_success": False,
                        "error": f"Blocked by Cloudflare ({', '.join(pre_diag['cf_markers'])})",
                        "final_result": None,
                        "cart": None,
                        "screenshot": None,
                    }
                )
                output_json_path.write_text(
                    json.dumps(results, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                continue

            agent_success = False
            agent_error: str | None = None
            final_text: str | None = None

            try:
                agent = Agent(
                    task=build_task_prompt(url),
                    llm=llm_spec,
                    browser=bu_browser,
                    tools=tools,
                )
                history = await asyncio.wait_for(
                    agent.run(max_steps=args.max_steps),
                    timeout=args.timeout,
                )
                final_text = (
                    history.final_result()
                    if hasattr(history, "final_result")
                    else str(history)
                )
                agent_success = bool(
                    history.is_done()
                    if hasattr(history, "is_done")
                    else getattr(history, "success", True)
                )
                if hasattr(history, "errors") and history.errors():
                    errs = [str(e) for e in history.errors() if e]
                    if errs:
                        agent_error = "; ".join(errs[-2:])
            except asyncio.TimeoutError:
                agent_error = f"Agent timed out after {args.timeout}s"
                print(f"  [Timeout] {agent_error}")
            except Exception as run_err:
                agent_error = str(run_err)
                print(f"  [Agent Error] {agent_error}")

            post_diag = await inspect_site_diagnostics(_CDP_URL, url)
            if cf_header_detected or (
                final_text and "blocked by cloudflare" in final_text.lower()
            ):
                post_diag["cloudflare"] = True

            cart_truth = await read_scoped_magento_cart(_CDP_URL, url)
            platform = post_diag["platform"]
            screenshot_saved: str | None = None

            if post_diag["cloudflare"]:
                status = "blocked_by_cloudflare"
            elif cart_truth.get("in_cart"):
                status = "success"
                shot_file = screenshot_dir / f"{idx:02d}_{domain_slug}.png"
                screenshot_saved = await capture_checkout_screenshot(
                    _CDP_URL, url, shot_file
                )
                print(
                    f"  [Verified] Cart confirmed (summary_count={cart_truth.get('summary_count')})."
                )
                if screenshot_saved:
                    print(f"  [Screenshot] Saved to {screenshot_saved}")
            elif platform not in ("Magento", "unknown"):
                status = "platform_mismatch"
                print(
                    f"  [Platform Mismatch] Detected {platform}; missing mage-cache-storage is expected."
                )
            else:
                status = "cart_verification_failed"
                print(f"  [Failed] Ground-truth cart empty (platform={platform}).")

            results.append(
                {
                    "url": url,
                    "platform": platform,
                    "cloudflare": post_diag["cloudflare"],
                    "cf_markers": post_diag["cf_markers"],
                    "status": status,
                    "agent_success": agent_success,
                    "error": agent_error,
                    "final_result": final_text,
                    "cart": cart_truth,
                    "screenshot": screenshot_saved,
                }
            )

            output_json_path.write_text(
                json.dumps(results, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            if status == "success" and args.stop_on_success:
                print("[Stop-on-Success] Stopping after first verified Magento cart.")
                break

        return results

    finally:
        if bu_browser is not None:
            try:
                await bu_browser.stop()
            except Exception:
                pass
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass
        if temp_profile_dir and os.path.exists(temp_profile_dir):
            shutil.rmtree(temp_profile_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 7. CLI Entrypoint (pre-parses --env-file before argparse reads env defaults)
# ---------------------------------------------------------------------------
def parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--env-file", default=".env", help="Path to .env file")
    pre_args, _ = pre_parser.parse_known_args(argv)

    env_path = Path(pre_args.env_file)
    if env_path.exists():
        load_dotenv(env_path)
    else:
        fallback_env = Path(__file__).resolve().parent / ".env"
        if fallback_env.exists():
            load_dotenv(fallback_env)

    parser = argparse.ArgumentParser(
        description="AI Browser Agent for Magento Add-to-Cart & Checkout Screenshot (Task 4)"
    )
    parser.add_argument(
        "--env-file", default=pre_args.env_file, help="Path to .env file"
    )
    parser.add_argument(
        "--urls", default=os.getenv("MAGENTO_URLS", "urls.txt"), help="Input URLs file"
    )
    parser.add_argument(
        "--llm",
        default=os.getenv("MAGENTO_LLM", "auto"),
        choices=["auto", "deepseek", "openai", "anthropic", "google"],
        help="LLM provider",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("DEEPSEEK_MODEL"),
        help="Model name (e.g. deepseek-chat, deepseek-flash)",
    )
    parser.add_argument(
        "--api-key", default=os.getenv("DEEPSEEK_API_KEY"), help="LLM API key"
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=int(os.getenv("MAGENTO_CDP_PORT", "9222")),
        help="CDP port",
    )
    parser.add_argument(
        "--profile-dir",
        default=os.getenv("MAGENTO_PROFILE_DIR"),
        help="Persistent Chromium profile dir",
    )
    parser.add_argument(
        "--channel",
        default=os.getenv("MAGENTO_CHANNEL") or None,
        help="Browser channel (chrome, msedge)",
    )
    parser.add_argument(
        "--executable-path",
        default=os.getenv("MAGENTO_EXECUTABLE_PATH"),
        help="Custom browser binary path",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=os.getenv("MAGENTO_HEADLESS", "false").lower() in {"1", "true", "yes"},
        help="Run browser in headless mode",
    )
    parser.add_argument(
        "--proxy",
        default=os.getenv("MAGENTO_PROXY"),
        help="Proxy URL scheme://[user:pass@]host[:port]",
    )
    parser.add_argument(
        "--user-agent",
        default=os.getenv("MAGENTO_USER_AGENT"),
        help="Custom User-Agent string",
    )
    parser.add_argument(
        "--cookies",
        default=os.getenv("MAGENTO_COOKIES"),
        help="Path to JSON cookies file",
    )
    parser.add_argument(
        "--stealth-js",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Inject stealth init script (default: enabled)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=int(os.getenv("MAGENTO_MAX_STEPS", "35")),
        help="Max agent steps per URL",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=int(os.getenv("MAGENTO_TIMEOUT", "240")),
        help="Timeout per URL in seconds",
    )
    parser.add_argument(
        "--stop-on-success",
        action="store_true",
        default=os.getenv("MAGENTO_STOP_ON_SUCCESS", "false").lower()
        in {"1", "true", "yes"},
        help="Stop after the first verified Magento cart",
    )
    parser.add_argument(
        "--screenshot-dir",
        default=os.getenv("MAGENTO_SCREENSHOT_DIR", "checkout_screenshots"),
        help="Directory for checkout screenshots",
    )
    parser.add_argument(
        "--output",
        default=os.getenv("MAGENTO_OUTPUT", "magento_results.json"),
        help="Output JSON report path",
    )

    return parser.parse_args(argv)


def main() -> None:
    args = parse_cli_args()
    results = asyncio.run(run_pipeline(args))
    print(f"\nDone. Processed {len(results)} URL(s). Report saved to: {args.output}")


if __name__ == "__main__":
    main()
