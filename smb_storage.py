"""ذخیره عکس فیش‌ها روی فایل‌سرور شرکت با پروتکل SMB (بدون mount).

این فایل کنار bot.py قرار می‌گیرد. تنظیمات از .env خوانده می‌شود و نام
متغیرها همان نام‌های سرویس‌های dcc-filing و dcc-vpis است:
    SMB_SERVER, SMB_SHARE, SMB_BASE_PATH, SMB_USERNAME, SMB_PASSWORD
    SMB_DOMAIN  (اختیاری)
    SMB_PORT    (اختیاری، پیش‌فرض 445)

تست اتصال:
    ./venv/bin/python smb_storage.py
"""

import asyncio
import errno
import logging
import os
import uuid
from contextlib import contextmanager

import smbclient

log = logging.getLogger("petty-cash-bot.smb")
logging.getLogger("smbprotocol").setLevel(logging.WARNING)  # لاگ عادی‌اش بسیار شلوغ است

CONNECT_TIMEOUT = 10  # ثانیه
SAVE_TIMEOUT = 60     # ثانیه؛ تا قطعی فایل‌سرور ربات را معطل نگذارد


def _base() -> str:
    parts = [os.environ["SMB_SERVER"], os.environ["SMB_SHARE"]]
    parts += os.environ["SMB_BASE_PATH"].replace("\\", "/").split("/")
    return "\\\\" + "\\".join(p.strip() for p in parts if p.strip())


@contextmanager
def _session():
    """برای هر عملیات یک اتصال تازه می‌سازد.

    اتصال نگه داشته نمی‌شود تا بعد از قطع یا ری‌استارت شدن فایل‌سرور،
    لازم نباشد ربات هم ری‌استارت شود.
    """
    server = os.environ["SMB_SERVER"]
    user = os.environ["SMB_USERNAME"]
    domain = os.getenv("SMB_DOMAIN", "").strip()
    cache: dict = {}
    opts = {"port": int(os.getenv("SMB_PORT") or 445), "connection_cache": cache}

    try:
        smbclient.register_session(
            server,
            username=f"{domain}\\{user}" if domain else user,
            password=os.environ["SMB_PASSWORD"],
            connection_timeout=CONNECT_TIMEOUT,
            **opts,
        )
        yield opts
    finally:
        smbclient.reset_connection_cache(fail_on_error=False, connection_cache=cache)


def _write(folder: str, base: str, ext: str, data: bytes, opts: dict) -> str:
    """اول با نام موقت می‌نویسد تا فایل نیمه‌کاره با نام اصلی نماند."""
    tmp = f"{folder}\\~{uuid.uuid4().hex}.tmp"

    try:
        with smbclient.open_file(tmp, mode="xb", **opts) as f:
            f.write(data)

        n = 1
        while True:
            suffix = "" if n == 1 else f"_{n}"
            path = f"{folder}\\{base}{suffix}{ext}"
            try:
                # اگر فایلی با این نام باشد خطا می‌دهد و بازنویسی نمی‌کند
                smbclient.rename(tmp, path, **opts)
                return path
            except OSError as e:
                if e.errno != errno.EEXIST:
                    raise
            n += 1

    except Exception:
        try:
            smbclient.remove(tmp, **opts)
        except Exception:
            pass
        raise


def _save(subdir: str, base: str, ext: str, data: bytes) -> str:
    with _session() as opts:
        root = _base()
        # پوشه اصلی عمداً ساخته نمی‌شود: اگر آدرس در .env اشتباه باشد باید خطا بدهد
        smbclient.stat(root, **opts)
        folder = f"{root}\\{subdir}"
        smbclient.makedirs(folder, exist_ok=True, **opts)
        return _write(folder, base, ext, data, opts)


def _delete(path: str) -> None:
    with _session() as opts:
        smbclient.remove(path, **opts)


def _check() -> None:
    with _session() as opts:
        root = _base()
        smbclient.stat(root, **opts)
        smbclient.remove(_write(root, "~bot-test", ".txt", b"test", opts), **opts)


async def save(subdir: str, base: str, ext: str, data: bytes) -> str:
    """فایل را ذخیره می‌کند و آدرس کامل آن را برمی‌گرداند."""
    return await asyncio.wait_for(
        asyncio.to_thread(_save, subdir, base, ext, data), SAVE_TIMEOUT
    )


async def delete(path: str) -> None:
    """پاک کردن عکسی که ثبت آن در دیتابیس ناموفق بوده است."""
    try:
        await asyncio.wait_for(asyncio.to_thread(_delete, path), SAVE_TIMEOUT)
    except Exception:
        log.exception("Could not delete %s", path)


async def log_status() -> None:
    """موقع روشن شدن ربات، وضعیت اتصال را در لاگ می‌نویسد."""
    try:
        await asyncio.wait_for(asyncio.to_thread(_check), SAVE_TIMEOUT)
        log.info("SMB storage OK: %s", _base())
    except Exception as e:
        log.error("SMB storage NOT available: %s: %s", type(e).__name__, e)


if __name__ == "__main__":
    import sys

    from dotenv import load_dotenv

    load_dotenv()
    logging.getLogger("smbprotocol").setLevel(logging.CRITICAL)
    try:
        _check()
    except KeyError as e:
        sys.exit(f"ERROR: {e} در .env نیست")
    except Exception as e:
        sys.exit(f"ERROR: {type(e).__name__}: {e}")
    print("OK:", _base())