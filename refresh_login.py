"""Refresh cookies without logging in through Playwright.

The login page rejects Playwright-controlled browser sessions. This script uses
a normal Chrome process for manual login, then exports cookies through the local
Chrome DevTools Protocol after login is already complete.
"""

import argparse
import asyncio
import base64
import ctypes
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from playwright.async_api import async_playwright

from stable_enter import (
    DEFAULT_LANDING_URL,
    DEFAULT_RESOLVED_ENTRY,
    PROXY_ENV_PASSWORD,
    PROXY_ENV_SERVER,
    PROXY_ENV_USERNAME,
    origin_from_url,
    save_resolved_entry,
    safe_proxy_label,
)

LANDING_URL = DEFAULT_LANDING_URL
COOKIE_FILE = Path("data/cookies.json")
RESOLVED_ENTRY_FILE = Path(DEFAULT_RESOLVED_ENTRY)
DEFAULT_PROFILE = Path("data/manual_chrome_profile")
DEFAULT_PORT = 9222
AUTH_COOKIE_NAMES = {"X-API-TOKEN", "X-API-UUID"}
CHROME_EPOCH_OFFSET_MICROSECONDS = 11644473600000000


def log(message: str) -> None:
    print(message, flush=True)


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def chrome_path() -> Path:
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("chrome.exe not found in the standard install paths")


def start_chrome(profile: Path, port: int | None, url: str, proxy_server: str = "") -> None:
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        str(chrome_path()),
        f"--user-data-dir={profile.resolve()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--lang=zh-CN",
        url,
    ]
    if port is not None:
        args.insert(1, f"--remote-debugging-port={port}")
    proxy_server = (proxy_server or "").strip()
    if proxy_server:
        args.insert(-1, f"--proxy-server={proxy_server}")
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("Opened normal Chrome for manual login.")
    log(f"Profile: {profile.resolve()}")
    if port is not None:
        log(f"DevTools: http://127.0.0.1:{port}")
    else:
        log("DevTools: disabled")
    if proxy_server:
        log(f"Proxy: {safe_proxy_label(proxy_server)}")
    log("If the landing page opens, click the web entry button, then finish login/CAPTCHA.")
    log("Finish login/CAPTCHA in that Chrome window, then run:")
    if port is None:
        log("  close this Chrome window")
        log("  python refresh_login.py --export-profile")
    else:
        log("  python refresh_login.py --export")


def page_business_url(contexts, landing_url: str) -> str:
    landing_host = landing_url.split("//", 1)[-1].split("/", 1)[0].lower()
    fallback = ""
    for context in contexts:
        for page in context.pages:
            url = page.url
            if not url.startswith("http"):
                continue
            if not fallback:
                fallback = url
            host = url.split("//", 1)[-1].split("/", 1)[0].lower()
            if host and host != landing_host:
                return url
    return fallback


async def export_cookies(port: int, cookie_file: Path, resolved_entry_file: Path, landing_url: str) -> int:
    endpoint = f"http://127.0.0.1:{port}"
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        try:
            contexts = browser.contexts
            if not contexts:
                raise RuntimeError("Chrome DevTools connected, but no browser context was found")

            cookies = await contexts[0].cookies()
            names = {cookie.get("name") for cookie in cookies}
            missing = sorted(AUTH_COOKIE_NAMES - names)
            if missing:
                log(f"auth cookies missing: {missing}")
                log("Make sure the normal Chrome window is logged in, then rerun: python refresh_login.py --export")
                return 2

            write_cookie_file(cookies, cookie_file)
            current_url = page_business_url(contexts, landing_url)
            if current_url and not current_url.startswith(landing_url.rstrip("/")):
                save_resolved_entry(
                    origin_from_url(current_url),
                    current_url,
                    "refresh_login_export",
                    landing_url,
                    str(resolved_entry_file),
                )
            else:
                log("No business-domain tab found; resolved entry was not updated.")
            return 0
        finally:
            await browser.close()


def chrome_time_to_unix(expires_utc: int | None) -> int:
    if not expires_utc:
        return -1
    return int((int(expires_utc) - CHROME_EPOCH_OFFSET_MICROSECONDS) / 1_000_000)


def same_site_from_chrome(value: int | None) -> str:
    return {1: "Lax", 2: "Strict", 3: "None"}.get(value, "")


def host_matches(cookie_host: str, allowed_hosts: set[str]) -> bool:
    host = (cookie_host or "").lstrip(".").lower()
    for allowed in allowed_hosts:
        allowed = allowed.lower()
        if host == allowed or host.endswith(f".{allowed}"):
            return True
    return False


def allowed_hosts_from_url(url: str) -> set[str]:
    host = urlsplit(url).hostname
    return {host.lower()} if host else set()


def profile_export_url(current_url: str, landing_url: str, resolved_entry_file: Path) -> str:
    current_host = urlsplit(current_url).hostname
    landing_host = urlsplit(landing_url).hostname
    if current_host and current_host != landing_host:
        return current_url
    try:
        payload = json.loads(resolved_entry_file.read_text(encoding="utf-8"))
        resolved = str(payload.get("base_url", "")).strip()
    except (OSError, ValueError, TypeError):
        resolved = ""
    return resolved or current_url


def dpapi_unprotect(data: bytes) -> bytes:
    if not data:
        return b""

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    blob_out = DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def chrome_master_key(profile: Path) -> bytes:
    local_state = profile / "Local State"
    if not local_state.exists():
        raise FileNotFoundError(f"Chrome Local State not found: {local_state}")

    payload = json.loads(local_state.read_text(encoding="utf-8"))
    encrypted_key = payload.get("os_crypt", {}).get("encrypted_key", "")
    if not encrypted_key:
        raise RuntimeError("Chrome Local State has no os_crypt.encrypted_key")

    raw = base64.b64decode(encrypted_key)
    if raw.startswith(b"DPAPI"):
        raw = raw[5:]
    return dpapi_unprotect(raw)


def decrypt_chrome_cookie(encrypted_value: bytes, plain_value: str, key: bytes) -> str:
    if plain_value:
        return plain_value
    if not encrypted_value:
        return ""

    if encrypted_value.startswith((b"v10", b"v11", b"v20")):
        nonce = encrypted_value[3:15]
        ciphertext_and_tag = encrypted_value[15:]
        return AESGCM(key).decrypt(nonce, ciphertext_and_tag, None).decode("utf-8", errors="replace")

    return dpapi_unprotect(encrypted_value).decode("utf-8", errors="replace")


def chrome_cookie_db(profile: Path) -> Path:
    candidates = [
        profile / "Default" / "Network" / "Cookies",
        profile / "Default" / "Cookies",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Chrome Cookies DB not found under {profile}")


def read_profile_cookies(profile: Path, allowed_hosts: set[str] | None = None) -> list[dict]:
    key = chrome_master_key(profile)
    source_db = chrome_cookie_db(profile)

    with TemporaryDirectory() as tmp:
        temp_db = Path(tmp) / "Cookies"
        shutil.copy2(source_db, temp_db)
        connection = sqlite3.connect(temp_db)
        try:
            rows = connection.execute(
                """
                SELECT host_key, name, value, encrypted_value, path, expires_utc,
                       is_secure, is_httponly, samesite
                FROM cookies
                """
            ).fetchall()
        finally:
            connection.close()

    cookies = []
    for host, name, value, encrypted_value, path, expires_utc, secure, http_only, same_site in rows:
        if allowed_hosts and not host_matches(host, allowed_hosts):
            continue
        cookie_value = decrypt_chrome_cookie(encrypted_value or b"", value or "", key)
        if not name or cookie_value == "":
            continue
        cookie = {
            "name": name,
            "value": cookie_value,
            "domain": host,
            "path": path or "/",
            "httpOnly": bool(http_only),
            "secure": bool(secure),
        }
        expires = chrome_time_to_unix(expires_utc)
        if expires > 0:
            cookie["expires"] = expires
        same_site_value = same_site_from_chrome(same_site)
        if same_site_value:
            cookie["sameSite"] = same_site_value
        cookies.append(cookie)
    return cookies


def write_cookie_file(cookies: list[dict], cookie_file: Path) -> None:
    cookie_file.parent.mkdir(parents=True, exist_ok=True)
    if cookie_file.exists():
        backup = cookie_file.with_name(f"{cookie_file.name}.bak_{timestamp()}")
        backup.write_text(cookie_file.read_text(encoding="utf-8"), encoding="utf-8")
        log(f"Backed up old cookies -> {backup}")
    temporary = cookie_file.with_name(f".{cookie_file.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, cookie_file)
    log(f"Saved {len(cookies)} cookies -> {cookie_file}")


def export_cookies_from_profile(
    profile: Path,
    cookie_file: Path,
    resolved_entry_file: Path,
    landing_url: str,
    current_url: str,
) -> int:
    current_url = profile_export_url(current_url, landing_url, resolved_entry_file)
    current_host = urlsplit(current_url).hostname
    landing_host = urlsplit(landing_url).hostname
    allowed_hosts = None if current_host == landing_host else allowed_hosts_from_url(current_url)
    cookies = read_profile_cookies(profile, allowed_hosts)
    names = {cookie.get("name") for cookie in cookies}
    missing = sorted(AUTH_COOKIE_NAMES - names)
    if missing:
        log(f"auth cookies missing: {missing}")
        log("Close the plain Chrome window after logging in, then rerun: python refresh_login.py --export-profile")
        return 2

    write_cookie_file(cookies, cookie_file)
    if current_url and not current_url.startswith(landing_url.rstrip("/")):
        save_resolved_entry(
            origin_from_url(current_url),
            current_url,
            "refresh_login_export_profile",
            landing_url,
            str(resolved_entry_file),
        )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Open normal Chrome for login and export cookies")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true", help="open normal Chrome for manual login")
    mode.add_argument("--export", action="store_true", help="export cookies from the opened Chrome")
    mode.add_argument("--open-plain", action="store_true", help="open Chrome without remote debugging")
    mode.add_argument("--export-profile", action="store_true", help="export cookies from the Chrome profile database")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--url", default=LANDING_URL)
    parser.add_argument("--cookies", default=str(COOKIE_FILE))
    parser.add_argument("--resolved-entry", default=str(RESOLVED_ENTRY_FILE))
    parser.add_argument("--proxy-server", default=os.getenv(PROXY_ENV_SERVER, ""))
    parser.add_argument("--proxy-username", default=os.getenv(PROXY_ENV_USERNAME, ""))
    parser.add_argument("--proxy-password", default=os.getenv(PROXY_ENV_PASSWORD, ""))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.export:
        raise SystemExit(
            asyncio.run(
                export_cookies(
                    args.port,
                    Path(args.cookies),
                    Path(args.resolved_entry),
                    args.url,
                )
            )
        )
    if args.export_profile:
        raise SystemExit(
            export_cookies_from_profile(
                Path(args.profile),
                Path(args.cookies),
                Path(args.resolved_entry),
                LANDING_URL,
                args.url,
            )
        )

    # Default behavior is open-only. Keeping this as the default prevents any
    # automation client from attaching while the CAPTCHA is being solved.
    if args.proxy_username or args.proxy_password:
        log("Proxy username/password are used by Playwright crawlers; normal Chrome may still prompt for proxy auth.")
    start_chrome(
        Path(args.profile),
        None if args.open_plain else args.port,
        args.url,
        args.proxy_server,
    )
    raise SystemExit(0)


if __name__ == "__main__":
    main()
