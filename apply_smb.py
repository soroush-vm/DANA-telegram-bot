"""bot.py را طوری تغییر می‌دهد که عکس فیش‌ها با smb_storage ذخیره شوند.

اجرا (یک بار، داخل پوشه ربات):
    ./venv/bin/python apply_smb.py

قبل از تغییر، نسخه پشتیبان bot.py.before-smb ساخته می‌شود. اگر حتی یکی از
بخش‌ها پیدا نشود، هیچ چیزی تغییر نمی‌کند.
"""

import re
import shutil
import sys
from pathlib import Path

BOT = Path(__file__).parent / "bot.py"
BACKUP = BOT.with_name("bot.py.before-smb")

STEPS = [
    (
        "import",
        r"^from dotenv import load_dotenv[ \t]*$",
        "import smb_storage\nfrom dotenv import load_dotenv",
    ),
    (
        "RECEIPTS_DIR",
        r'^RECEIPTS_DIR = Path\(__file__\)\.parent / "receipts"\s+'
        r"RECEIPTS_DIR\.mkdir\([^)]*\)[ \t]*$",
        "# عکس‌ها روی فایل‌سرور شرکت ذخیره می‌شوند (smb_storage.py و SMB_* در .env)",
    ),
    (
        "post_init",
        r'^    log\.info\("Database pool opened"\)[ \t]*$',
        '    log.info("Database pool opened")\n\n    await smb_storage.log_status()',
    ),
    (
        "file name",
        r"(?:^    # -+ [^\n]* -+\n\s*?)?"
        r'^    month_dir = RECEIPTS_DIR / f"\{now:%Y-%m\}".*?^    base = \((.*?)^    \)[ \t]*$'
        r".*?^        n \+= 1[ \t]*$",
        "    # ---------- ساخت نام فایل ----------\n\n"
        r"    base = (\1    )" '\n\n    ext = ctx.user_data["ext"]\n\n    path = None',
    ),
    (
        "download",
        r"^        await tg_file\.download_to_drive\(path\)[ \t]*$",
        "        data = bytes(await tg_file.download_as_bytearray())\n\n"
        "        # ---------- ذخیره عکس روی فایل‌سرور ----------\n\n"
        '        path = await smb_storage.save(f"{now:%Y-%m}", base, ext, data)',
    ),
    (
        "cleanup",
        r"^        path\.unlink\(missing_ok=True\)[ \t]*$",
        "        if path:\n            await smb_storage.delete(path)",
    ),
    ("log", r"^        path\.name,[ \t]*$", "        path,"),
]


def main():
    src = BOT.read_text(encoding="utf-8")

    if "smb_storage" in src:
        sys.exit("bot.py قبلاً تغییر داده شده است.")

    for name, pattern, new in STEPS:
        src, count = re.subn(pattern, new, src, flags=re.M | re.S)
        if count != 1:
            sys.exit(f"بخش «{name}» {count} بار پیدا شد (باید 1 باشد). bot.py تغییر نکرد.")

    if "RECEIPTS_DIR" in src:
        sys.exit("RECEIPTS_DIR هنوز جای دیگری استفاده شده است. bot.py تغییر نکرد.")

    compile(src, "bot.py", "exec")
    shutil.copy2(BOT, BACKUP)
    BOT.write_text(src, encoding="utf-8")
    print(f"OK: bot.py تغییر کرد. نسخه قبلی: {BACKUP.name}")


if __name__ == "__main__":
    main()