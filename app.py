#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, re, sys, time, random, shutil, json

def _load_local_env():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and v and not os.environ.get(k):
                    os.environ[k] = v
    except Exception:
        pass

_load_local_env()

SERVERS_RAW = (os.environ.get('G4F_SERVERS') or os.environ.get('SERVERS') or "").strip()
IGN         = (os.environ.get('G4F_IGN') or "").strip()
BROWSER_CHANNEL = os.environ.get('BROWSER_CHANNEL') or ""
SECURITY_TIMEOUT = int(os.environ.get('SECURITY_TIMEOUT') or "240")
VOTES_PER_RUN = int(os.environ.get('G4F_VOTES_PER_RUN') or "1")
VOTE_INTERVAL = int(os.environ.get('G4F_VOTE_INTERVAL') or "330")
COOKIE_RAW = (os.environ.get('G4F_COOKIE') or "").strip()

BASE_URL = "https://gaming4free.net"
CONTROL_URL = "https://control.gaming4free.net"

try:
    from patchright.sync_api import sync_playwright
    USING_PATCHRIGHT = True
except ImportError:
    from playwright.sync_api import sync_playwright
    USING_PATCHRIGHT = False

CF_IFRAME_SELECTOR = 'iframe[src*="challenges.cloudflare.com"]'
SECURITY_TITLE_HINTS = ('security verification', 'just a moment', 'attention required',
                        'checking your browser', 'one more step')
DEFAULT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')

CAP_HOURS = 48

NAME_A = ["Lunar", "Nova", "Pixel", "Shadow", "Crimson", "Frost", "Ember", "Storm",
          "Echo", "Neon", "Solar", "Vivid", "Quiet", "Rapid", "Silver", "Amber",
          "Cobalt", "Maple", "Orbit", "Drift", "Aster", "Blaze", "Cedar", "Dusk",
          "Flint", "Glow", "Haze", "Indigo", "Jade", "Kite", "Lumen", "Mist"]
NAME_B = ["Fox", "Panda", "Wolf", "Otter", "Falcon", "Tiger", "Lynx", "Raven",
          "Crane", "Bison", "Koi", "Moth", "Hawk", "Bear", "Seal", "Heron",
          "Badger", "Finch", "Gecko", "Ibis", "Lark", "Marten", "Newt", "Puma"]

def random_ign():
    return f"{random.choice(NAME_A)}{random.choice(NAME_B)}{random.randint(2, 99)}"

def log(message):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", flush=True)

def _parse_servers(raw):
    out = []
    for part in re.split(r'[,\s]+', raw or ""):
        part = part.strip()
        if not part:
            continue
        if part.startswith("http"):
            url = part
        elif part.startswith("/"):
            url = BASE_URL + part
        else:
            url = BASE_URL + "/servers/" + part
        slug = url.rstrip("/").split("/")[-1]
        out.append({"slug": slug, "url": url})
    return out

def _has_interstitial_iframe(page):
    try:
        for h in page.query_selector_all(CF_IFRAME_SELECTOR):
            if '/turnstile/' not in (h.get_attribute('src') or ''):
                return True
    except Exception:
        pass
    return False

def _is_security_check_page(page):
    try:
        title = (page.title() or '').lower()
        if any(h in title for h in SECURITY_TITLE_HINTS):
            return True
    except Exception:
        return True
    try:
        return page.evaluate("""() => {
            const t = document.body ? document.body.innerText.slice(0,5000).toLowerCase() : '';
            return t.includes('verify you are human') || t.includes('checking your browser');
        }""")
    except Exception:
        return True

def _find_visible_cf_frames(page):
    out = []
    try:
        for h in page.query_selector_all(CF_IFRAME_SELECTOR):
            try:
                b = h.bounding_box()
                if b and b['width'] > 10 and b['height'] > 10:
                    out.append(h)
            except Exception:
                continue
    except Exception:
        pass
    return out

def _click_cf_checkbox(page, frame_el=None):
    for frame in page.frames:
        if 'challenges.cloudflare.com' not in (frame.url or ''):
            continue
        try:
            cb = frame.locator('input[type="checkbox"]')
            if cb.count() == 0:
                continue
            try:
                cb.first.click(force=True, timeout=3000)
                return True
            except Exception:
                try:
                    cb.first.dispatch_event('click')
                    return True
                except Exception:
                    pass
        except Exception:
            continue
    if frame_el is None:
        return False
    try:
        frame_el.scroll_into_view_if_needed(timeout=3000)
        box = frame_el.bounding_box()
        if not box or box['width'] < 10:
            return False
        x = box['x'] + 28
        y = box['y'] + box['height'] / 2
        page.mouse.move(x - random.uniform(40, 70), y + random.uniform(-10, 10))
        time.sleep(random.uniform(0.2, 0.5))
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.1, 0.25))
        page.mouse.down()
        time.sleep(random.uniform(0.05, 0.12))
        page.mouse.up()
        return True
    except Exception:
        return False

TOKEN_CACHE = {"v": None, "at": 0}

def _get_turnstile_token(page, allow_cache=False):
    tok = None
    try:
        tok = page.evaluate("""() => {
            if (window.turnstile && typeof window.turnstile.getResponse === 'function') {
                let t = null;
                try { t = window.turnstile.getResponse(); } catch(e) {}
                if (t && t.length > 30) return t;
                for (let i = 0; i < 5; i++) {
                    try { t = window.turnstile.getResponse(String(i)); } catch(e) { t = null; }
                    if (t && t.length > 30) return t;
                }
            }
            const inp = document.querySelector('input[name="cf-turnstile-response"]');
            if (inp && inp.value && inp.value.length > 30) return inp.value;
            return null;
        }""")
    except Exception:
        tok = None
    if tok:
        TOKEN_CACHE.update({"v": tok, "at": time.time()})
        return tok
    if allow_cache and TOKEN_CACHE["v"] and (time.time() - TOKEN_CACHE["at"]) < 240:
        return TOKEN_CACHE["v"]
    return None

def _captcha_pending(page):
    try:
        return page.evaluate("""() => {
            const hasWidget = !!document.querySelector(
                '[id*="cf-chl-widget"], .cf-turnstile, #cf-turnstile, input[name="cf-turnstile-response"]');
            const inp = document.querySelector('input[name="cf-turnstile-response"]');
            const hasToken = !!(inp && inp.value && inp.value.length > 30);
            return hasWidget && !hasToken;
        }""")
    except Exception:
        return False

def handle_cloudflare(page, timeout=None):
    if timeout is None:
        timeout = SECURITY_TIMEOUT
    def active():
        return _has_interstitial_iframe(page) or _is_security_check_page(page)
    if not active():
        return True
    log("Cloudflare security check detected...")
    time.sleep(2)
    start = time.time()
    last_click = 0
    clear = 0
    while time.time() - start < timeout:
        if not active():
            clear += 1
            if clear >= 2:
                return True
            time.sleep(1)
            continue
        clear = 0
        if time.time() - last_click > 6:
            frames = _find_visible_cf_frames(page)
            if frames:
                log("Clicking CF verification...")
                if _click_cf_checkbox(page, frames[-1]):
                    last_click = time.time()
                    time.sleep(random.uniform(2, 4))
                    continue
        time.sleep(1)
    log("CF verification timed out")
    return False

def solve_turnstile(page, timeout=240, max_clicks=4, grace=40):
    if _get_turnstile_token(page):
        return True

    frames = _find_visible_cf_frames(page)
    if not frames:
        for _ in range(20):
            time.sleep(1.5)
            if _get_turnstile_token(page):
                return True
            frames = _find_visible_cf_frames(page)
            if frames:
                break
        if not frames:
            if _captcha_pending(page):
                log("Turnstile placeholder present but not rendered")
                return False
            return True

    for _ in range(5):
        if _get_turnstile_token(page):
            log("Turnstile auto-passed")
            return True
        time.sleep(1)

    log("Solving Turnstile...")
    start = time.time()
    clicks = 0
    last_click = 0
    while time.time() - start < timeout:
        if _get_turnstile_token(page):
            log(f"Turnstile passed (clicks={clicks}, elapsed={int(time.time() - start)}s)")
            return True

        frames = _find_visible_cf_frames(page)
        if not frames:
            time.sleep(2)
            if _get_turnstile_token(page):
                log("Turnstile passed")
                return True
            log("Turnstile widget disappeared with no token")
            break

        if clicks == 0:
            log("Clicking Turnstile checkbox (1st time)...")
            _click_cf_checkbox(page, frames[-1])
            clicks = 1
            last_click = time.time()
            time.sleep(4)
            continue

        waited = time.time() - last_click
        if clicks < max_clicks and waited > grace:
            log(f"Waited {int(waited)}s with no result, retrying click ({clicks + 1})...")
            _click_cf_checkbox(page, frames[-1])
            clicks += 1
            last_click = time.time()
            time.sleep(4)
            continue

        time.sleep(2)

    tok = bool(_get_turnstile_token(page))
    if tok:
        log("Turnstile passed")
    else:
        log(f"Turnstile failed (clicks={clicks}, elapsed={int(time.time() - start)}s)")
    return tok

def _detect_channel():
    if BROWSER_CHANNEL:
        return BROWSER_CHANNEL
    if sys.platform == 'win32':
        for ch, paths in {
            'msedge': [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
            'chrome': [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                       r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
        }.items():
            if any(os.path.exists(p) for p in paths):
                return ch
        return None
    if shutil.which("google-chrome") or shutil.which("google-chrome-stable"):
        return "chrome"
    if shutil.which("microsoft-edge"):
        return "msedge"
    return "chrome"

def open_browser(p):
    proxy_server = os.environ.get("PROXY_SERVER", "").strip()
    proxy_user   = os.environ.get("PROXY_USER", "").strip()
    proxy_pass   = os.environ.get("PROXY_PASS", "").strip()

    proxy_arg = None
    if proxy_server:
        proxy_arg = {"server": proxy_server}
        if proxy_user and proxy_pass:
            proxy_arg["username"] = proxy_user
            proxy_arg["password"] = proxy_pass
        log(f"Using proxy: {proxy_server} (auth={'yes' if proxy_user else 'no'})")

    channel = _detect_channel()
    if USING_PATCHRIGHT and channel:
        try:
            browser = p.chromium.launch(channel=channel, headless=False,
                                        args=['--disable-infobars'], proxy=proxy_arg)
            ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, proxy=proxy_arg)
            ctx.add_init_script("try { sessionStorage.setItem('__g4f_adblock','1'); } catch(e) {}")
            log(f"Launching stealth browser (patchright + {channel})")
            return browser, ctx.new_page()
        except Exception as e:
            log(f"patchright launch failed: {e}")
    log("Using bundled chromium")
    browser = p.chromium.launch(headless=False,
        args=['--no-sandbox', '--disable-blink-features=AutomationControlled', '--disable-infobars'],
        proxy=proxy_arg)
    ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, user_agent=DEFAULT_UA, proxy=proxy_arg)
    page = ctx.new_page()
    page.add_init_script("try { Object.defineProperty(navigator,'webdriver',{get:()=>undefined}); } catch(e) {}")
    return browser, page

def _parse_cookie(raw):
    if not raw:
        return []
    if ';' in raw or (('=' in raw) and not raw.startswith('eyJ')):
        out = []
        for part in raw.split(';'):
            part = part.strip()
            if '=' in part:
                n, v = part.split('=', 1)
                if n.strip() and v.strip():
                    out.append((n.strip(), v.strip()))
        return out
    return [("pelican_session", raw)]

def apply_cookies(ctx):
    pairs = _parse_cookie(COOKIE_RAW)
    if not pairs:
        return False
    cookies = []
    for name, value in pairs:
        for dom in ("control.gaming4free.net", ".gaming4free.net"):
            cookies.append({
                "name": name, "value": value, "domain": dom, "path": "/",
                "httpOnly": True, "secure": True, "sameSite": "Lax",
            })
    try:
        ctx.add_cookies(cookies)
        log(f"Injected login cookies: {[n for n, _ in pairs]} ({len(cookies)} entries)")
        return True
    except Exception as e:
        log(f"Cookie injection failed: {e}")
        return False

def _check_login(page):
    try:
        page.goto(CONTROL_URL + "/", wait_until="domcontentloaded", timeout=45000)
        time.sleep(4)
        body = page.locator("body").inner_text()
        if "/login" in (page.url or "") or "Continue with Discord" in body:
            log("Login cookie expired")
            return False
        log(f"Login state valid: {page.title()!r}")
        return True
    except Exception as e:
        log(f"Login check error: {e}")
        return False

def _dismiss_adblock_overlay(page):
    try:
        removed = page.evaluate("""() => {
            let n = 0;
            document.querySelectorAll('#__g4f_adblock_overlay').forEach(o => { o.remove(); n++; });
            return n;
        }""")
        if removed:
            log(f"Removed adblock overlay ({removed})")
        return removed > 0
    except Exception:
        return False

def read_remaining(page):
    try:
        data = page.evaluate("""() => {
            const out = {text: null, hours: null, votesToday: null, voted: false, cap: null};
            const t = document.body.innerText;
            const m = t.match(/expires in\\s*([0-9]+)\\s*h\\s*([0-9]+)\\s*m/i);
            if (m) {
                out.text = `${m[1]}h ${m[2]}m`;
                out.hours = parseInt(m[1]) + parseInt(m[2]) / 60;
            } else {
                const m2 = t.match(/expires in\\s*([0-9]+)\\s*m/i);
                if (m2) { out.text = `${m2[1]}m`; out.hours = parseInt(m2[1]) / 60; }
            }
            const m3 = t.match(/VOTES TODAY\\s*\\n?\\s*(\\d+)/i);
            if (m3) out.votesToday = parseInt(m3[1]);
            const m4 = t.match(/(\\d+)\\s*h\\s*cap/i);
            if (m4) out.cap = parseInt(m4[1]);
            const btn = document.querySelector('#sd-vote-btn');
            if (btn && /VOTED/i.test(btn.innerText || '')) out.voted = true;
            return out;
        }""")
        return data.get("text") or "unknown", data.get("hours"), data
    except Exception as e:
        log(f"read_remaining error: {e}")
        return "unknown", None, {}

def _vote_button_state(page):
    try:
        return page.evaluate("""() => {
            const b = document.querySelector('#sd-vote-btn');
            if (!b) return {found: false};
            return {found: true, text: (b.innerText||'').trim(), disabled: !!b.disabled,
                    voted: /VOTED/i.test(b.innerText||'')};
        }""")
    except Exception:
        return {"found": False}

LAST_VOTE_RESP = {"status": None, "body": None, "at": 0}
CONSOLE_LOG = []

def _attach_vote_listener(page):
    def on_resp(r):
        try:
            if '/vote' not in r.url.lower() or r.request.method != 'POST':
                return
            try:
                body = r.text()
            except Exception:
                body = ""
            LAST_VOTE_RESP.update({"status": r.status, "body": body, "at": time.time()})
            log(f"Vote API: {r.status} {body[:300]}")
        except Exception:
            pass
    page.on("response", on_resp)

    def on_console(m):
        try:
            if m.type in ("error", "warning"):
                CONSOLE_LOG.append(f"{m.type}: {(m.text or '')[:180]}")
                del CONSOLE_LOG[:-20]
        except Exception:
            pass
    page.on("console", on_console)

def _api_vote(page, slug, ign):
    cached = TOKEN_CACHE["v"] if (TOKEN_CACHE["v"] and (time.time() - TOKEN_CACHE["at"]) < 240) else None
    py_token = _get_turnstile_token(page, allow_cache=True)
    try:
        res = page.evaluate("""async (args) => {
            const {slug, ign, cached} = args;
            let token = null;
            try {
                if (window.turnstile && typeof window.turnstile.getResponse === 'function') {
                    token = window.turnstile.getResponse() || null;
                    if (!token) {
                        for (let i = 0; i < 5; i++) {
                            try { token = window.turnstile.getResponse(String(i)); } catch(e) {}
                            if (token && token.length > 30) break;
                        }
                    }
                }
                if (!token) {
                    const inp = document.querySelector('input[name="cf-turnstile-response"]');
                    if (inp && inp.value && inp.value.length > 30) token = inp.value;
                }
            } catch (e) {}
            if (!token && cached) token = cached;
            if (!token) return {error: 'no-token'};
            try {
                const r = await fetch(
                    `https://control.gaming4free.net/api/servers/${slug}/vote`,
                    {method: 'POST',
                     headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
                     body: JSON.stringify({'cf-turnstile-response': token,
                                           'voter_name': ign,
                                           'ad_watched': '0'})});
                return {status: r.status, body: (await r.text()).slice(0, 500),
                        tokenLen: token.length, usedCache: !!(cached && token === cached)};
            } catch (e) { return {error: String(e).slice(0, 200)}; }
        }""", {"slug": slug, "ign": ign, "cached": cached})
        log(f"[{slug}] API response: {json.dumps(res, ensure_ascii=False)[:400]}")
        if res and res.get("body"):
            LAST_VOTE_RESP.update({"status": res.get("status"),
                                   "body": res["body"], "at": time.time()})
            log(f"Vote API: {res.get('status')} {res['body'][:300]}")
            return res

        if py_token or cached:
            try:
                import json as _json
                r = page.request.post(
                    f"https://control.gaming4free.net/api/servers/{slug}/vote",
                    data=_json.dumps({"cf-turnstile-response": py_token or cached,
                                      "voter_name": ign,
                                      "ad_watched": "0"}),
                    headers={"Content-Type": "application/json",
                             "Accept": "application/json",
                             "Origin": BASE_URL,
                             "Referer": BASE_URL + "/"})
                body = r.text()[:400]
                log(f"[{slug}] request fallback: {r.status} {body[:200]}")
                if body:
                    LAST_VOTE_RESP.update({"status": r.status, "body": body, "at": time.time()})
                return {"status": r.status, "body": body, "via": "request"}
            except Exception as e:
                log(f"[{slug}] request fallback failed: {e}")
        return res
    except Exception as e:
        log(f"API submit error: {e}")
        return None

def _vote_success_text(page):
    try:
        return page.evaluate("""() => {
            const m = document.querySelector('.vote-modal');
            const t = m ? (m.innerText || '') : (document.body ? document.body.innerText : '');
            return /minutes?\\s+added|thanks for supporting/i.test(t);
        }""")
    except Exception:
        return False

def _vote_api_data():
    body = LAST_VOTE_RESP.get("body") or ""
    if not body:
        return {}
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _fmt_hours(h):
    if h is None:
        return None
    try:
        h = float(h)
        return f"{int(h)}h {int(round((h - int(h)) * 60))}m"
    except Exception:
        return None

def _vote_api_verdict():
    data = _vote_api_data()
    if data:
        if data.get("success") is True:
            return "ok"
        low = json.dumps(data, ensure_ascii=False).lower()
    else:
        low = (LAST_VOTE_RESP.get("body") or "").lower()
        if not low:
            return "unknown"
    if any(k in low for k in ("cooldown", "too soon", "wait", "try again", "rate limit", "slow down")):
        return "cooldown"
    if any(k in low for k in ("cap", "max", "limit reached", "full")):
        return "cap"
    if any(k in low for k in ('"ok":true', '"success":true', "added", "voted")):
        return "ok"
    return "unknown"

def _safe_screenshot(page, path):
    try:
        page.screenshot(path=path)
    except Exception:
        pass

def vote_server(page, server, ign):
    slug = server["slug"]
    url = server["url"]
    try:
        log(f"[{slug}] Opening server page...")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        handle_cloudflare(page)
        time.sleep(3)

        _dismiss_adblock_overlay(page)
        time.sleep(1)

        before_txt, before_h, info = read_remaining(page)
        votes_before = info.get("votesToday")
        log(f"[{slug}] Remaining {before_txt}, votes today {votes_before}, cap {info.get('cap')}h")

        if before_h is not None and before_h >= CAP_HOURS:
            log(f"[{slug}] Already at {CAP_HOURS}h cap, skipping")
            return "NOT_TIME", before_txt, before_txt

        st = _vote_button_state(page)
        if st.get("voted"):
            log(f"[{slug}] Button shows VOTED ({st.get('text')}), skipping")
            return "NOT_TIME", before_txt, before_txt
        if st.get("disabled"):
            log(f"[{slug}] Vote button disabled ({st.get('text')})")
            return "NOT_TIME", before_txt, before_txt

        log(f"[{slug}] Clicking VOTE button...")
        page.locator('#sd-vote-btn').first.click(timeout=10000)
        time.sleep(3)

        modal = page.evaluate("""() => {
            const m = document.querySelector('.vote-modal');
            if (!m) return null;
            const r = m.getBoundingClientRect();
            return {visible: r.width > 0 && r.height > 0,
                    text: (m.innerText||'').trim().slice(0, 200)};
        }""")
        if not modal or not modal.get("visible"):
            log(f"[{slug}] Vote modal did not appear: {modal}")
            _dismiss_adblock_overlay(page)
            _safe_screenshot(page, f"vote_no_modal_{slug}.png")
            return False, before_txt, before_txt

        try:
            ign_in = page.locator('#vm-ign')
            if ign_in.count() > 0:
                ign_in.fill(ign)
                log(f"[{slug}] Vote name: {ign}")
        except Exception as e:
            log(f"[{slug}] Filling name failed (ignorable): {e}")
        time.sleep(1)

        if not solve_turnstile(page, timeout=200):
            log(f"[{slug}] Turnstile not rendered/passed, reloading once...")
            try:
                page.reload(wait_until="domcontentloaded", timeout=60000)
                handle_cloudflare(page)
                time.sleep(5)
                _dismiss_adblock_overlay(page)
                time.sleep(1)
                page.locator('#sd-vote-btn').first.click(timeout=10000)
                time.sleep(4)
                try:
                    page.locator('#vm-ign').fill(ign)
                except Exception:
                    pass
                time.sleep(1)
            except Exception as e:
                log(f"[{slug}] Reload retry error: {e}")
            if not solve_turnstile(page, timeout=180):
                log(f"[{slug}] Turnstile still failed, giving up this run")
                _safe_screenshot(page, f"vote_captcha_fail_{slug}.png")
                return False, before_txt, before_txt

        enabled = False
        for _ in range(15):
            d = page.evaluate("() => { const b=document.querySelector('#vm-submit'); return b? b.disabled : null; }")
            if d is False:
                enabled = True
                break
            time.sleep(2)
        if not enabled:
            log(f"[{slug}] Submit button never enabled")
            _safe_screenshot(page, f"vote_submit_disabled_{slug}.png")
            return False, before_txt, before_txt

        log(f"[{slug}] Submitting vote (direct API call)...")
        LAST_VOTE_RESP.update({"status": None, "body": None, "at": 0})
        _api_vote(page, slug, ign)

        api_early = _vote_api_data()
        if api_early.get("success") is True:
            gain = api_early.get("minutes_per_vote")
            after_early = _fmt_hours(api_early.get("hours_remaining")) or before_txt
            log(f"[{slug}] Vote succeeded! {before_txt} -> {after_early}"
                + (f" (+{gain} min)" if gain else ""))
            return True, before_txt, after_early

        if not LAST_VOTE_RESP.get("body"):
            log(f"[{slug}] Direct API gave no response, clicking submit button...")
            try:
                page.locator('#vm-submit').first.click(timeout=10000)
            except Exception as e:
                log(f"[{slug}] Submit click failed: {e}")
            for _ in range(15):
                time.sleep(2)
                if LAST_VOTE_RESP.get("body"):
                    break

        success_text = False
        after_txt, after_h, info2 = before_txt, before_h, info
        votes_after = votes_before
        for i in range(10):
            time.sleep(2)
            success_text = _vote_success_text(page)
            after_txt, after_h, info2 = read_remaining(page)
            votes_after = info2.get("votesToday")
            if success_text:
                break
            if votes_before is not None and votes_after is not None and votes_after > votes_before:
                break

        st2 = _vote_button_state(page)
        verdict = _vote_api_verdict()
        api = _vote_api_data()
        api_hours = api.get("hours_remaining")
        if api_hours is not None:
            after_txt = _fmt_hours(api_hours) or after_txt
            try:
                after_h = float(api_hours)
            except Exception:
                pass
        if api.get("vote_count_today") is not None:
            votes_after = api["vote_count_today"]
        log(f"[{slug}] After vote: remaining {after_txt}, votes today {votes_after}, "
            f"button {st2.get('text')!r}, success text {success_text}, API verdict {verdict}")

        voted_ok = bool(st2.get("voted"))
        votes_up = (votes_before is not None and votes_after is not None
                    and votes_after > votes_before)
        time_up = (before_h is not None and after_h is not None and after_h > before_h)

        if success_text or voted_ok or votes_up or time_up or verdict == "ok":
            gain = api.get("minutes_per_vote")
            log(f"[{slug}] Vote succeeded! {before_txt} -> {after_txt}"
                + (f" (+{gain} min)" if gain else ""))
            return True, before_txt, after_txt

        if verdict in ("cooldown", "cap"):
            log(f"[{slug}] Server rejected ({verdict}), treating as cooldown/cap and skipping")
            return "NOT_TIME", before_txt, after_txt

        body_raw = (LAST_VOTE_RESP.get("body") or "").lstrip()
        if body_raw.startswith("<"):
            log(f"[{slug}] API returned an HTML block page (HTTP {LAST_VOTE_RESP.get('status')}), "
                f"exit IP may be flagged by Cloudflare; skipping")
            return "NOT_TIME", before_txt, after_txt

        if not LAST_VOTE_RESP.get("body"):
            log(f"[{slug}] No vote API response after submit, assuming cooldown; skipping")
            return "NOT_TIME", before_txt, after_txt

        msgs = page.evaluate("""() => {
            const out = [];
            document.querySelectorAll('[role="alert"], .alert, .toast, [class*="toast"], [class*="Toast"]')
                .forEach(m => { const r = m.getBoundingClientRect(); const t = (m.innerText||'').trim();
                                if (t && r.width > 0) out.push(t.slice(0, 200)); });
            return out;
        }""")
        log(f"[{slug}] No success sign; page messages: {msgs}, API response: {(LAST_VOTE_RESP.get('body') or '')[:200]}")
        _safe_screenshot(page, f"vote_no_change_{slug}.png")
        return False, before_txt, after_txt
    except Exception as e:
        log(f"[{slug}] Vote error: {e}")
        _safe_screenshot(page, f"vote_error_{slug}.png")
        return False, "unknown", "unknown"

def main():
    servers = _parse_servers(SERVERS_RAW)
    if not servers:
        log("No servers configured (G4F_SERVERS), exiting")
        log("Example: G4F_SERVERS=/servers/fun or /servers/fun,/servers/other")
        sys.exit(1)

    ign = IGN or random_ign()
    log(f"Target servers: {[s['slug'] for s in servers]}")
    log(f"Vote name: {ign}")

    with sync_playwright() as p:
        browser = None
        try:
            browser, page = open_browser(p)
            page.set_default_timeout(20000)
            _attach_vote_listener(page)

            if COOKIE_RAW:
                apply_cookies(page.context)
                _check_login(page)

            results = []
            for svc in servers:
                last = ("NOT_TIME", "unknown", "unknown")
                for n in range(max(1, VOTES_PER_RUN)):
                    result, before, after = vote_server(page, svc, ign)
                    last = (result, before, after)
                    if result is not True:
                        break
                    if n < VOTES_PER_RUN - 1:
                        log(f"Waiting {VOTE_INTERVAL}s cooldown before next vote ({n + 2}/{VOTES_PER_RUN})...")
                        time.sleep(VOTE_INTERVAL)
                results.append((svc["slug"],) + last)

            has_fail = any(r[1] is False for r in results)
            for slug, result, before, after in results:
                if result is True:
                    label = "vote succeeded"
                elif result == "NOT_TIME":
                    label = "cooldown / cap reached"
                else:
                    label = "vote FAILED"
                log(f"{'OK' if result is True else ('SKIP' if result == 'NOT_TIME' else 'FAIL')} "
                    f"{slug}: {label} ({before} -> {after})")

            sys.exit(1 if has_fail else 0)
        except Exception as e:
            log(f"Run error: {e}")
            sys.exit(1)
        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass

if __name__ == "__main__":
    main()
