#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, sys, time, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as A
from app import (log, open_browser, handle_cloudflare, solve_turnstile,
                 apply_cookies, _check_login, COOKIE_RAW, CONTROL_URL,
                 sync_playwright)

ONLY = [s.strip() for s in (os.environ.get('G4F_SERVERS') or "").split(",") if s.strip()]


def remaining(page):
    try:
        return page.evaluate("""() => {
            const m = document.body.innerText.match(/([\\d]{1,3}:[\\d]{2}:[\\d]{2})\\s*remaining/i);
            return m ? m[1] : null;
        }""")
    except Exception:
        return None


def to_secs(hms):
    if not hms:
        return None
    try:
        p = [int(x) for x in hms.split(":")]
        while len(p) < 3:
            p.insert(0, 0)
        return p[0] * 3600 + p[1] * 60 + p[2]
    except Exception:
        return None


def get_servers(page):
    try:
        d = page.evaluate("""async () => {
            try {
                const r = await fetch('/api/client', {headers: {'Accept': 'application/json'}});
                if (!r.ok) return {__err: r.status};
                return await r.json();
            } catch (e) { return {__err: String(e).slice(0, 80)}; }
        }""")
        if not d.get("__err"):
            out = []
            for item in d.get("data", []):
                a = item.get("attributes", {})
                rn = a.get("renewal") or {}
                out.append({
                    "id": a.get("identifier"),
                    "name": a.get("name") or a.get("identifier"),
                    "seconds": rn.get("seconds_remaining"),
                    "expires_at": rn.get("expires_at"),
                })
            if out:
                return out
        else:
            log(f"Page API returned {d['__err']}, falling back to link extraction")
    except Exception as e:
        log(f"Page API error: {e}")

    try:
        page.goto(CONTROL_URL + "/", wait_until="domcontentloaded", timeout=60000)
        time.sleep(6)
        found = page.evaluate("""() => {
            const out = [];
            document.querySelectorAll('a[href*="/server/"]').forEach(a => {
                const h = a.getAttribute('href') || '';
                const parts = h.split('/');
                const i = parts.indexOf('server');
                const sid = (i >= 0 && parts[i + 1]) ? parts[i + 1] : null;
                const t = (a.innerText || '').trim().split('\\n')[0];
                if (sid && !out.some(x => x.id === sid))
                    out.push({id: sid, name: t || sid});
            });
            return out;
        }""")
        for x in found:
            x["seconds"] = None
            x["expires_at"] = None
        return found
    except Exception as e:
        log(f"Link extraction error: {e}")
        return []


def _safe_shot(page, path):
    try:
        page.screenshot(path=path)
    except Exception:
        pass


def renew_server(page, srv):
    sid, name = srv["id"], srv["name"]
    url = f"{CONTROL_URL}/server/{sid}/console"
    try:
        log(f"[{name}] Opening console...")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        handle_cloudflare(page)
        time.sleep(8)

        before = remaining(page)
        log(f"[{name}] Remaining before: {before}")

        btn = page.locator('.rt-btn-free').first
        if btn.count() == 0:
            log(f"[{name}] +90min button not found")
            _safe_shot(page, f"renew_no_btn_{sid}.png")
            return False, before or "unknown", before or "unknown"

        try:
            if btn.is_disabled():
                log(f"[{name}] +90min button disabled (cooldown), skipping")
                return "NOT_TIME", before or "unknown", before or "unknown"
        except Exception:
            pass

        btn_text = page.evaluate("""() => {
            const b = document.querySelector('.rt-btn-free');
            return b ? b.innerText.trim() : null;
        }""")
        log(f"[{name}] Button text: {btn_text!r}")
        if btn_text and 'cd' in btn_text.lower():
            log(f"[{name}] Cooldown ({btn_text}), skipping")
            return "NOT_TIME", before or "unknown", before or "unknown"

        st = page.evaluate("""() => {
            const el = document.querySelector('.rt-btn-free');
            if (!el) return null;
            const d = (el._x_dataStack && el._x_dataStack[0]) || null;
            if (!d) return {noData: true};
            return {
                extendDisabled: d.extendDisabled ?? null,
                adLoading: d.adLoading ?? null,
                adWaiting: d.adWaiting ?? null,
                adCooldown: d.adCooldown ?? null,
                isNativeApp: d.isNativeApp ?? null,
                expiresTimestamp: d.expiresTimestamp ?? null
            };
        }""")
        log(f"[{name}] Button state: {json.dumps(st, ensure_ascii=False) if st else 'null'}")
        if st and st.get("extendDisabled") is True and not st.get("isNativeApp"):
            log(f"[{name}] Renewal button in cooldown state, skipping")
            return "NOT_TIME", before or "unknown", before or "unknown"

        A._dismiss_adblock_overlay(page)
        time.sleep(1)

        log(f"[{name}] Clicking +90 min ...")
        clicked = False
        try:
            page.evaluate("""() => { const b = document.querySelector('.rt-btn-free'); if (b) b.click(); }""")
            clicked = True
        except Exception:
            pass
        if not clicked:
            try:
                btn.click(timeout=8000)
                clicked = True
            except Exception:
                log(f"[{name}] Button click failed")
                return False, before or "unknown", before or "unknown"
        time.sleep(4)

        appeared = False
        for _ in range(8):
            ok = page.evaluate("""() => /verify you.re human/i.test(document.body.innerText)""")
            if ok:
                appeared = True
                break
            time.sleep(1)
        log(f"[{name}] Verification modal: {'appeared' if appeared else 'not shown (maybe direct)'}")

        if appeared:
            if not solve_turnstile(page, timeout=200):
                log(f"[{name}] Turnstile failed")
                _safe_shot(page, f"renew_captcha_fail_{sid}.png")
                return False, before or "unknown", before or "unknown"

        log(f"[{name}] Waiting for renewal to take effect...")
        after = before
        cd_shown = False
        for _ in range(20):
            time.sleep(3)
            st2 = page.evaluate("""() => {
                const b = document.querySelector('.rt-btn-free');
                const m = document.body.innerText.match(/([\\d]{1,3}:[\\d]{2}:[\\d]{2})\\s*remaining/i);
                return {btn: b ? b.innerText.trim() : null, rem: m ? m[1] : null};
            }""")
            after = st2.get("rem") or after
            if st2.get("btn") and 'cd' in st2["btn"].lower():
                cd_shown = True
                log(f"[{name}] Button entered cooldown: {st2['btn']}")
                break
            a, b = to_secs(after), to_secs(before)
            if a is not None and b is not None and a > b + 60:
                break

        b_sec, a_sec = to_secs(before), to_secs(after)
        if cd_shown or (b_sec is not None and a_sec is not None and a_sec > b_sec + 60):
            gain = (a_sec - b_sec) / 60
            log(f"[{name}] Renewal succeeded! {before} -> {after} (+{gain:.0f} min)")
            return True, before, after

        log(f"[{name}] Remaining did not increase: {before} -> {after}")
        _safe_shot(page, f"renew_no_change_{sid}.png")
        return False, before or "unknown", after or "unknown"
    except Exception as e:
        log(f"[{name}] Renewal error: {e}")
        _safe_shot(page, f"renew_error_{sid}.png")
        return False, "unknown", "unknown"


def main():
    if not COOKIE_RAW:
        log("Missing G4F_COOKIE (login cookie); this script requires login state")
        sys.exit(1)

    log("Mode: panel renewal (+90 min per run)")
    with sync_playwright() as p:
        browser = None
        try:
            browser, page = open_browser(p)
            page.set_default_timeout(30000)

            apply_cookies(page.context)
            if not _check_login(page):
                log("Login cookie invalid, exiting (update G4F_COOKIE)")
                sys.exit(1)

            servers = get_servers(page)
            if not servers:
                log("Failed to get server list")
                sys.exit(1)
            log(f"Servers on account: {len(servers)}")

            if ONLY:
                picked = [s for s in servers if s["id"] in ONLY or s["name"] in ONLY]
                if picked:
                    servers = picked
                else:
                    log(f"G4F_SERVERS {ONLY} matched none, using all")

            results = []
            for srv in servers:
                log(f"--- {srv['name']} ({srv['id']}) currently "
                    f"{(srv['seconds'] or 0)/3600:.2f}h ---")
                result, before, after = renew_server(page, srv)
                results.append((srv["name"], result, before, after))

            has_fail = any(r[1] is False for r in results)
            for name, result, before, after in results:
                if result is True:
                    label = "renewal succeeded"
                elif result == "NOT_TIME":
                    label = "cooldown / no renewal needed"
                else:
                    label = "renewal FAILED"
                log(f"{'OK' if result is True else ('SKIP' if result == 'NOT_TIME' else 'FAIL')} "
                    f"{name}: {label} ({before} -> {after})")
            sys.exit(1 if has_fail else 0)
        except SystemExit:
            raise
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
