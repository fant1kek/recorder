import json
import os
import random
import shutil
import time
from playwright.sync_api import Page

PATH_TO_VIDEO_FOLDER = "./video"

def smooth_move(page: Page, target_x: float, target_y: float, steps: int = 55):
    try:
        current = page.evaluate("window.__lastMousePos")
    except Exception:
        current = None
        
    if not current:
        current = {"x": 100, "y": 100}
        
    start_x, start_y = current["x"], current["y"]
    
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)
        
        x = start_x + (target_x - start_x) * t
        y = start_y + (target_y - start_y) * t
        page.mouse.move(x, y)
        page.wait_for_timeout(15)

def trigger_red_ripple(page: Page, x: float, y: float):
    try:
        page.evaluate(f"window.CreateRipple({x}, {y});")
        page.wait_for_timeout(50)
    except Exception:
        pass

def move_and_click(page: Page, selector: str):
    el = page.wait_for_selector(selector, state="visible", timeout=30000)
    box = el.bounding_box()
    if box:
        target_x = box["x"] + box["width"] / 2
        target_y = box["y"] + box["height"] / 2
        
        smooth_move(page, target_x, target_y)
        trigger_red_ripple(page, target_x, target_y)
        
        page.mouse.down()
        page.wait_for_timeout(50)
        page.mouse.up()
        return target_x, target_y
    raise Exception(f"Element not found for click: {selector}")

def human_type(page: Page, selector: str, text: str):
    el = page.wait_for_selector(selector, state="visible", timeout=30000)
    el.focus()
    for char in text:
        page.keyboard.type(char)
        page.wait_for_timeout(int((0.15 + random.random() * 0.1) * 1000))

def CaptureVideo_Magento(
    url,
    company_name,
    language,
    country,
    postcode,
    city,
    street,
    house_no,
):
    from playwright.sync_api import sync_playwright

    os.makedirs(PATH_TO_VIDEO_FOLDER, exist_ok=True)
    viewport_size = {"width": 1280, "height": 720}
    zoom_events = []
    is_zoomed = False

    p = sync_playwright().start()
    browser = p.chromium.launch(headless=False)

    recording_start_t = time.perf_counter()
    context = browser.new_context(
        record_video_dir=PATH_TO_VIDEO_FOLDER,
        record_video_size=viewport_size,
        viewport=viewport_size,
    )

    def on_zoom_event(_source, payload):
        nonlocal is_zoomed
        is_zoomed = not is_zoomed
        event_type = "in" if is_zoomed else "out"
        t_sec = round(time.perf_counter() - recording_start_t, 3)

        zoom_events.append(
            {
                "t": t_sec,
                "x": int(round(payload["x"])),
                "y": int(round(payload["y"])),
                "type": event_type,
            }
        )
        return event_type

    context.expose_binding("__recordZoomEvent", on_zoom_event)
    
    init_script = """
    (() => {
        window.__lastMousePos = { x: 100, y: 100 };
        window.__zoomActive = false;
        
        const container = document.createElement('div');
        container.id = 'custom-playwright-cursor-container';
        container.style.position = 'fixed';
        container.style.top = '0';
        container.style.left = '0';
        container.style.width = '100vw';
        container.style.height = '100vh';
        container.style.pointerEvents = 'none';
        container.style.zIndex = '999999';
        
        const cursor = document.createElement('div');
        cursor.style.position = 'absolute';
        cursor.style.width = '64px';
        cursor.style.height = '64px';
        cursor.style.transform = 'translate(-32px, -32px)';
        cursor.style.display = 'none';
        
        const circle = document.createElement('div');
        circle.style.position = 'absolute';
        circle.style.width = '64px';
        circle.style.height = '64px';
        circle.style.borderRadius = '50%';
        circle.style.backgroundColor = 'rgba(255, 255, 0, 0.3)';
        
        const arrow = document.createElement('div');
        arrow.style.position = 'absolute';
        arrow.style.top = '32px';
        arrow.style.left = '32px';
        arrow.style.width = '32px';
        arrow.style.height = '32px';
        arrow.innerHTML = `
            <svg width="32" height="32" viewBox="0 0 32 32" fill="none" xmlns="http://w3.org">
                <path d="M2 2L14 30L19 19L30 14L2 2Z" fill="white" stroke="black" stroke-width="2" stroke-linejoin="round"/>
            </svg>
        `;
        
        cursor.appendChild(circle);
        cursor.appendChild(arrow);
        container.appendChild(cursor);
        
        const inject = () => {
            if (!document.getElementById('custom-playwright-cursor-container') && document.body) {
                document.body.appendChild(container);
            }
        };
        
        window.addEventListener('mousemove', (e) => {
            inject();
            window.__lastMousePos = { x: e.clientX, y: e.clientY };
            cursor.style.display = 'block';
            cursor.style.left = `${e.clientX}px`;
            cursor.style.top = `${e.clientY}px`;
        });
        
        window.CreateRipple = (x, y, color = 'rgba(255, 0, 0, 0.9)', maxSize = 75) => {
            inject();
            const ripple = document.createElement('div');
            ripple.style.position = 'absolute';
            ripple.style.left = `${x}px`;
            ripple.style.top = `${y}px`;
            ripple.style.width = '0px';
            ripple.style.height = '0px';
            ripple.style.borderRadius = '50%';
            ripple.style.border = `5px solid ${color}`;
            ripple.style.transform = 'translate(-50%, -50%)';
            ripple.style.transition = 'all 0.45s ease-out';
            ripple.style.pointerEvents = 'none';
            
            container.appendChild(ripple);
            
            setTimeout(() => {
                ripple.style.width = '70px';
                ripple.style.height = '70px';
                ripple.style.opacity = '0';
            }, 10);
            
            setTimeout(() => { ripple.remove(); }, 500);
        };

        window.__zoomAt = async (x, y) => {
            inject();
            const targetX = typeof x === 'number' ? x : window.__lastMousePos.x;
            const targetY = typeof y === 'number' ? y : window.__lastMousePos.y;

            let eventType = 'in';
            if (typeof window.__recordZoomEvent === 'function') {
                eventType = await window.__recordZoomEvent({ x: targetX, y: targetY });
            } else {
                window.__zoomActive = !window.__zoomActive;
                eventType = window.__zoomActive ? 'in' : 'out';
            }

            const ringColor = eventType === 'in' ? 'rgba(0, 220, 90, 0.95)' : 'rgba(0, 140, 255, 0.95)';
            window.CreateRipple(targetX, targetY, ringColor, 115);

            return eventType;
        };

        window.addEventListener('keydown', (e) => {
            if (e.key === 'F5') {
                e.preventDefault();
                e.stopPropagation();
                window.__zoomAt(window.__lastMousePos.x, window.__lastMousePos.y);
            }
        }, true);
        
        window.addEventListener('mousedown', (e) => {
            window.CreateRipple(e.clientX, e.clientY);
        });
        
        window.ShowCallout = (text, bgColor = '#ffff00', textColor = '#000000', fade = 2000) => {
            inject();
            const callout = document.createElement('div');
            callout.style.position = 'fixed';
            callout.style.bottom = '40px';
            callout.style.right = '40px';
            callout.style.backgroundColor = bgColor;
            callout.style.color = textColor;
            callout.style.padding = '15px 25px';
            callout.style.fontFamily = 'sans-serif';
            callout.style.fontSize = '16pt';
            callout.style.fontWeight = 'bold';
            callout.style.borderRadius = '8px';
            callout.style.boxShadow = '0 4px 15px rgba(0,0,0,0.3)';
            callout.style.zIndex = '9999999';
            callout.style.opacity = '0';
            callout.style.transition = `opacity ${fade}ms ease-in-out`;
            callout.innerText = text;
            
            document.body.appendChild(callout);
            setTimeout(() => { callout.style.opacity = '1'; }, 50);
            
            setTimeout(() => {
                callout.style.opacity = '0';
                setTimeout(() => { callout.remove(); }, fade);
            }, fade + 2000);
        };
    })();
    """
    context.add_init_script(init_script)
    page = context.new_page()
    
    try:
        page.goto(url, wait_until="domcontentloaded")
        search_input_selector = 'textarea[name="q"], input[name="q"], #search_form_input_homepage'
        page.wait_for_selector(search_input_selector, state="visible", timeout=30000)
        
        page.evaluate(f"window.ShowCallout('Searching for Magento developers in {city}...', '#ffff00', '#000000', 300)")
        page.wait_for_timeout(400)
        
        search_input_selector = 'textarea[name="q"], input[name="q"], #search_form_input_homepage'
        tx, ty = move_and_click(page, search_input_selector)
        page.wait_for_timeout(100)
        
        query_text = f"Magento developer in {city}"
        human_type(page, search_input_selector, query_text)
        page.wait_for_timeout(600) 

        try:
            search_button_selector = (
                'button[type="submit"][class*="submitButton"], '
                'button[type="submit"][class*="footerSearchButton"], '
                'button[type="submit"][aria-label="Search"], '
                'button[type="submit"][aria-label="Поиск"]'
            )
            move_and_click(page, search_button_selector)
        except Exception:
            page.keyboard.press("Enter")
        
        page.wait_for_timeout(400)
        
        result_link_selector = '[data-testid="mainline-result-list"] a[data-testid="result-title-a"], article h2 a[href^="http"], .links_main a.result__url'
        page.wait_for_selector(result_link_selector, state="visible", timeout=30000)
        page.wait_for_timeout(500)
        
        try:
            with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                move_and_click(page, result_link_selector)
        except Exception:
            pass

        page.wait_for_timeout(5000)
        raw_video_path = page.video.path()
        success = True
        
    except Exception as e:
        print(f"Error during execution for {company_name}: {e}")
        raw_video_path = None
    finally:
        context.close()
        browser.close()
        p.stop()
        
    if success and raw_video_path and os.path.exists(raw_video_path):
        final_filename = f"{company_name}.webm"
        dest_path = os.path.join(PATH_TO_VIDEO_FOLDER, final_filename)
        shutil.move(raw_video_path, dest_path)
        abs_video_path = os.path.abspath(dest_path)

    if zoom_events:
        sidecar_path = f"{abs_video_path}.zoom.json"
        sidecar_data = {
            "viewport": viewport_size,
            "fps": 50,
            "zoom_factor": 2.0,
            "ramp_sec": 1.0,
            "events": zoom_events,
        }
        
        with open(sidecar_path, "w", encoding="utf-8") as sf:
            json.dump(sidecar_data, sf, indent=2)
        return abs_video_path

        if not success and raw_video_path and os.path.exists(raw_video_path):
            os.remove(raw_video_path)
        
    return None
