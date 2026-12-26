import os
import re
import logging
import asyncio
from datetime import datetime
from pathlib import Path

import smb_storage
from dotenv import load_dotenv
from psycopg_pool import AsyncConnectionPool

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)


# ---------- تنظیمات اولیه ----------

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

log = logging.getLogger("petty-cash-bot")

# لاگ httpx آدرس کامل درخواست‌ها را می‌نویسد که توکن ربات داخل آن است
logging.getLogger("httpx").setLevel(logging.WARNING)


# ---------- تنظیمات ربات ----------

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]

DATABASE_URL = os.environ["DATABASE_URL"]

ALLOWED = {
    int(x)
    for x in os.getenv("ALLOWED_USER_IDS", "").split(",")
    if x.strip()
}

CURRENCY_LABEL = os.getenv("CURRENCY_LABEL", "ریال")


# ---------- مسیر ذخیره فیش‌ها ----------

# عکس‌ها روی فایل‌سرور شرکت ذخیره می‌شوند (smb_storage.py و SMB_* در .env)


# ---------- تنظیمات مکالمه ----------

BTN_SUBMIT = "ارسال فیش مصرف تنخواه شرکت"

DEPARTMENTS = ["مالی", "بازرگانی", "اداری", "مهندسی"]

PHOTO, NAME, AMOUNT , DEPARTMENT = range(4)


# ---------- اتصال PostgreSQL ----------

pool = AsyncConnectionPool(
    DATABASE_URL,
    min_size=1,
    max_size=5,
    open=False,
)


# ---------- مدیریت اتصال دیتابیس ----------

async def post_init(app: Application):
    await pool.open()

    log.info("Database pool opened")

    await smb_storage.log_status()


async def post_shutdown(app: Application):
    await pool.close()

    log.info("Database pool closed")


# ---------- توابع کمکی ----------

def main_keyboard():
    return ReplyKeyboardMarkup(
        [[BTN_SUBMIT]],
        resize_keyboard=True,
    )

def department_keyboard():
    rows = [[d] for d in DEPARTMENTS]
    rows.append(["لغو"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def is_allowed(update: Update) -> bool:
    user = update.effective_user

    # اگر لیست کاربران مجاز خالی باشد،
    # هیچ کاربری اجازه استفاده ندارد.
    return user is not None and user.id in ALLOWED


def normalize_digits(s: str) -> str:
    """
    ارقام فارسی و عربی را به انگلیسی تبدیل می‌کند
    و جداکننده‌های مبلغ را حذف می‌کند.
    """

    fa = "۰۱۲۳۴۵۶۷۸۹"
    ar = "٠١٢٣٤٥٦٧٨٩"

    for i in range(10):
        s = s.replace(fa[i], str(i))
        s = s.replace(ar[i], str(i))

    for ch in [",", "،", "٬", " "]:
        s = s.replace(ch, "")

    return s


def safe_part(s: str) -> str:
    """
    نام مصرف‌کننده را برای استفاده در نام فایل امن می‌کند.

    فاصله‌ها و کاراکترهای غیرمجاز به خط تیره تبدیل می‌شوند.
    """

    s = re.sub(
        r'[\\/:*?"<>|\s_]+',
        "-",
        s.strip(),
    )

    return s.strip("-")[:50] or "unknown"


# ---------- شروع ربات ----------

async def start(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    if not is_allowed(update):
        await update.message.reply_text(
            "شما اجازه استفاده از این ربات را ندارید."
        )
        return

    await update.message.reply_text(
        "سلام!\n"
        "برای ثبت فیش تنخواه، دکمه زیر را بزنید.",
        reply_markup=main_keyboard(),
    )


# ---------- شروع ثبت فیش ----------

# async def begin(
#     update: Update,
#     ctx: ContextTypes.DEFAULT_TYPE,
# ):
#     if not is_allowed(update):
#         await update.message.reply_text(
#             "شما اجازه استفاده از این ربات را ندارید."
#         )

#         return ConversationHandler.END

#     ctx.user_data.clear()

#     await update.message.reply_text(
#         "لطفاً عکس فیش را ارسال کنید.\n"
#         "(برای لغو: /cancel)",
#         reply_markup=ReplyKeyboardRemove(),
#     )

#     return PHOTO

async def begin(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    if not is_allowed(update):
        await update.message.reply_text(
            "شما اجازه استفاده از این ربات را ندارید."
        )

        return ConversationHandler.END

    ctx.user_data.clear()

    await update.message.reply_text(
        "این فیش مربوط به کدام واحد است؟",
        reply_markup=department_keyboard(),
    )

    return DEPARTMENT

async def got_department(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    text = update.message.text.strip()

    if text == "لغو":
        return await cancel(update, ctx)

    if text not in DEPARTMENTS:
        await update.message.reply_text(
            "لطفاً یکی از واحدهای لیست را انتخاب کنید:",
            reply_markup=department_keyboard(),
        )

        return DEPARTMENT

    ctx.user_data["department"] = text

    await update.message.reply_text(
        "لطفاً عکس فیش را ارسال کنید.\n"
        "(برای لغو: /cancel)",
        reply_markup=ReplyKeyboardRemove(),
    )

    return PHOTO
# ---------- دریافت عکس فیش ----------

async def got_photo(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    msg = update.message

    if msg.photo:
        # بزرگ‌ترین سایز عکس تلگرام
        file_id = msg.photo[-1].file_id

        ext = ".jpg"

    else:
        # عکس ارسال‌شده به صورت Document
        doc = msg.document

        file_id = doc.file_id

        ext = Path(
            doc.file_name or ""
        ).suffix.lower() or ".jpg"

    # عکس فعلاً دانلود نمی‌شود.
    # بعد از دریافت نام و مبلغ ذخیره خواهد شد.

    ctx.user_data["file_id"] = file_id

    ctx.user_data["ext"] = ext

    await update.message.reply_text(
        "نام و نام خانوادگی کسی که تنخواه را مصرف کرده "
        "را بنویسید:"
    )

    return NAME


# ---------- اگر پیام عکس نبود ----------

async def not_photo(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    await update.message.reply_text(
        "لطفاً فقط عکس فیش را ارسال کنید.\n"
        "(برای لغو: /cancel)"
    )

    return PHOTO


# ---------- دریافت نام مصرف‌کننده ----------

async def got_name(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    name = update.message.text.strip()

    if len(name) < 3:
        await update.message.reply_text(
            "نام معتبر نیست. دوباره وارد کنید:"
        )

        return NAME

    ctx.user_data["name"] = name

    await update.message.reply_text(
        f"مبلغ را به {CURRENCY_LABEL} "
        "(فقط عدد) وارد کنید:"
    )

    return AMOUNT


# ---------- دریافت مبلغ و ثبت فیش ----------

async def got_amount(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    raw = normalize_digits(
        update.message.text.strip()
    )

    if not raw.isdigit() or int(raw) <= 0:
        await update.message.reply_text(
            "مبلغ باید یک عدد معتبر باشد. دوباره وارد کنید:"
        )

        return AMOUNT

    amount = int(raw)

    name = ctx.user_data["name"]

    now = datetime.now().astimezone()

    # ---------- ساخت نام فایل ----------

    base = (
        f"{safe_part(name)}_"
        f"{now:%Y-%m-%d}_"
        f"{amount}"
    )

    ext = ctx.user_data["ext"]

    path = None

    try:
        # ---------- دانلود عکس از تلگرام ----------

        tg_file = await ctx.bot.get_file(
            ctx.user_data["file_id"]
        )

        data = bytes(await tg_file.download_as_bytearray())

        # ---------- ذخیره عکس روی فایل‌سرور ----------

        path = await smb_storage.save(f"{now:%Y-%m}", base, ext, data)

        # ---------- ثبت اطلاعات در PostgreSQL ----------

        async with pool.connection() as conn:

            cur = await conn.execute(
                """
                INSERT INTO receipts (
                    spender_name,
                    amount,
                    created_at,
                    department
                )
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name,
                    amount,
                    now,
                    ctx.user_data.get("department", "نامشخص"),
                ),
            )

            row = await cur.fetchone()
        
    except Exception:
        log.exception(
            "Failed to save receipt"
        )

        # اگر ثبت ناموفق بود،
        # فایل دانلودشده را پاک می‌کنیم.

        if path:
            await smb_storage.delete(path)

        await update.message.reply_text(
            "⚠️ خطا در ثبت فیش.\n"
            "لطفاً دوباره تلاش کنید.",
            reply_markup=main_keyboard(),
        )

        ctx.user_data.clear()

        return ConversationHandler.END

    # ---------- ثبت موفق ----------

    receipt_id = row[0]

    log.info(
        "Receipt %s saved: %s",
        receipt_id,
        path,
    )

    # await update.message.reply_text(
    #     f"✅ فیش با موفقیت ثبت شد.\n\n"
    #     f"شماره پیگیری: {receipt_id}\n"
    #     f"نام: {name}\n"
    #     f"مبلغ: {amount:,} {CURRENCY_LABEL}",
    #     reply_markup=main_keyboard(),
    # )
    await update.message.reply_text(
        f"✅ فیش با موفقیت ثبت شد.\n\n"
        f"شماره پیگیری: {receipt_id}\n"
        f"واحد: {ctx.user_data.get('department', 'نامشخص')}\n"
        f"نام: {name}\n"
        f"مبلغ: {amount:,} {CURRENCY_LABEL}",
        reply_markup=main_keyboard(),
    )

    ctx.user_data.clear()

    return ConversationHandler.END


# ---------- لغو ثبت فیش ----------

async def cancel(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    ctx.user_data.clear()

    await update.message.reply_text(
        "ثبت فیش لغو شد.",
        reply_markup=main_keyboard(),
    )

    return ConversationHandler.END


# ---------- پیام خارج از مکالمه ----------

async def no_conversation(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    """
    با هر بار اجرای دوباره ربات، مکالمه‌های نیمه‌کاره از بین می‌روند
    ولی دکمه‌های قدیمی در تلگرام می‌مانند. اینجا کیبورد درست برمی‌گردد.
    """

    if not is_allowed(update):
        await update.message.reply_text(
            "شما اجازه استفاده از این ربات را ندارید."
        )
        return

    await update.message.reply_text(
        "ثبت فیش در جریان نیست.\n"
        "برای شروع، دکمه زیر را بزنید.",
        reply_markup=main_keyboard(),
    )


# ---------- مدیریت خطاها ----------

async def on_error(
    update: object,
    ctx: ContextTypes.DEFAULT_TYPE,
):
    log.error(
        "Unhandled error",
        exc_info=ctx.error,
    )


# ---------- راه‌اندازی ربات ----------

def main():

    # اصلاح خطای Event Loop در Python 3.14
    # قبل از اجرای run_polling یک Event Loop ایجاد می‌کنیم.

    loop = asyncio.new_event_loop()

    asyncio.set_event_loop(loop)

    # ---------- ساخت Application ----------

    app = (
        Application.builder()
        .token(TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # ---------- تعریف ConversationHandler ----------

    # conv = ConversationHandler(

    #     entry_points=[
    #         MessageHandler(
    #             filters.Text([BTN_SUBMIT]),
    #             begin,
    #         )
    #     ],

    #     states={

    #         PHOTO: [
    #             MessageHandler(
    #                 filters.PHOTO | filters.Document.IMAGE,
    #                 got_photo,
    #             ),

    #             MessageHandler(
    #                 ~filters.COMMAND,
    #                 not_photo,
    #             ),
    #         ],

    #         NAME: [
    #             MessageHandler(
    #                 filters.TEXT & ~filters.COMMAND,
    #                 got_name,
    #             )
    #         ],

    #         AMOUNT: [
    #             MessageHandler(
    #                 filters.TEXT & ~filters.COMMAND,
    #                 got_amount,
    #             )
    #         ],

    #     },

    #     fallbacks=[
    #         CommandHandler(
    #             "cancel",
    #             cancel,
    #         )
    #     ],
    # )
    conv = ConversationHandler(

        entry_points=[
            MessageHandler(
                filters.Text([BTN_SUBMIT]) & filters.ChatType.PRIVATE,
                begin,
            )
        ],

        states={

            DEPARTMENT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    got_department,
                )
            ],

            PHOTO: [
                MessageHandler(
                    filters.PHOTO | filters.Document.IMAGE,
                    got_photo,
                ),

                MessageHandler(
                    ~filters.COMMAND,
                    not_photo,
                ),
            ],

            NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    got_name,
                )
            ],

            AMOUNT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    got_amount,
                )
            ],

        },

        fallbacks=[
            CommandHandler(
                "cancel",
                cancel,
            )
        ],

        # دکمه «ارسال فیش» وسط مکالمه هم ثبت را از اول شروع می‌کند
        allow_reentry=True,
    )

    # ---------- ثبت Handlerها ----------

    app.add_handler(
        CommandHandler(
            "start",
            start,
        )
    )

    app.add_handler(conv)

    # باید آخر از همه بماند: هر پیامی که بالا جواب نگرفته باشد
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE,
            no_conversation,
        )
    )

    app.add_error_handler(on_error)

    # ---------- اجرای Polling ----------

    app.run_polling()


# ---------- اجرای مستقیم فایل ----------

if __name__ == "__main__":
    main()