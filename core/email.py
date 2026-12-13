"""Email delivery service using Resend REST API."""

import asyncio
import html
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import Request as UrlRequest, urlopen

from core.config import settings
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"


def _send_resend_email_sync(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> dict:
    """Send an email synchronously via Resend's HTTP API."""
    if not settings.RESEND_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email service is not configured on the server",
        )

    payload = json.dumps(
        {
            "from": settings.EMAIL_FROM,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
    ).encode("utf-8")

    req = UrlRequest(
        RESEND_API_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.RESEND_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "Bilitiko-API/1.0",
        },
        method="POST",
    )

    try:
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        logger.error("Resend API error (%s): %s", exc.code, err_body)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send verification email",
        )
    except URLError as exc:
        logger.error("Unable to reach Resend API: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send verification email",
        )


async def send_otp_email(to_email: str, first_name: str, otp_code: str) -> None:
    """Send a 6-digit Persian OTP verification email via Resend."""
    safe_name = html.escape(first_name.strip() or "کاربر گرامی")
    expire_minutes = settings.OTP_EXPIRE_MINUTES
    subject = f"کد تأیید حساب کاربری بیلیتیکو: {otp_code}"

    html_body = f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>تأیید حساب کاربری بیلیتیکو</title>
  </head>
  <body style="margin:0;padding:0;background-color:#f4f7fb;font-family:Tahoma,'Segoe UI',Arial,sans-serif;direction:rtl;text-align:right;color:#1f2937;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background-color:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e5e7eb;">
            <tr>
              <td style="background:linear-gradient(135deg,#1d91cc 0%,#0f6da0 100%);padding:24px 28px;text-align:center;">
                <h1 style="margin:0;color:#ffffff;font-size:22px;font-weight:700;">بیلیتیکو</h1>
                <p style="margin:6px 0 0;color:#e0f2fe;font-size:13px;">تأیید آدرس ایمیل حساب کاربری</p>
              </td>
            </tr>
            <tr>
              <td style="padding:28px;">
                <p style="margin:0 0 12px;font-size:15px;line-height:1.8;">سلام <strong>{safe_name}</strong> عزیز،</p>
                <p style="margin:0 0 22px;font-size:14px;line-height:1.8;color:#4b5563;">
                  برای تکمیل ثبت‌نام و فعال‌سازی حساب کاربری خود در بیلیتیکو، کد تأیید زیر را در سایت وارد کنید:
                </p>
                <div style="background-color:#f0f9ff;border:1px dashed #1d91cc;border-radius:12px;padding:18px;text-align:center;margin:0 0 22px;">
                  <span dir="ltr" style="display:inline-block;font-size:32px;font-weight:700;letter-spacing:10px;color:#0c4a6e;font-family:'Courier New',Courier,monospace;">{otp_code}</span>
                </div>
                <p style="margin:0 0 10px;font-size:13px;line-height:1.7;color:#6b7280;">
                  این کد تا <strong>{expire_minutes} دقیقه</strong> معتبر است.
                </p>
                <p style="margin:0;font-size:12px;line-height:1.7;color:#9ca3af;">
                  اگر شما درخواست ایجاد حساب کاربری نداده‌اید، می‌توانید این ایمیل را نادیده بگیرید.
                </p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""

    text_body = (
        f"سلام {first_name.strip() or 'کاربر گرامی'}،\n\n"
        f"کد تأیید حساب کاربری شما در بیلیتیکو: {otp_code}\n"
        f"این کد تا {expire_minutes} دقیقه معتبر است.\n\n"
        "اگر شما این درخواست را ثبت نکرده‌اید، این ایمیل را نادیده بگیرید."
    )

    await asyncio.to_thread(
        _send_resend_email_sync,
        to_email,
        subject,
        html_body,
        text_body,
    )


async def send_contact_reply_email(
    to_email: str,
    user_name: str,
    reference_code: str,
    subject: str,
    reply_body: str,
    admin_name: str,
) -> None:
    """Send a Persian HTML email replying to a /contact email-support message via Resend."""
    safe_name = html.escape(user_name.strip() or "کاربر گرامی")
    safe_subject = html.escape(subject.strip())
    safe_reply = html.escape(reply_body.strip()).replace("\n", "<br />")
    safe_admin = html.escape(admin_name.strip() or "تیم پشتیبانی بیلیتیکو")
    safe_ref = html.escape(reference_code)

    email_subject = f"پاسخ پشتیبانی بیلیتیکو ({reference_code}): {subject.strip()}"

    html_body = f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>پاسخ پشتیبانی بیلیتیکو</title>
  </head>
  <body style="margin:0;padding:0;background-color:#f4f8fb;font-family:Tahoma,'Segoe UI',Arial,sans-serif;direction:rtl;text-align:right;color:#1f2937;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background-color:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e3ecf2;">
            <tr>
              <td style="background:linear-gradient(135deg,#1d91cc 0%,#11577a 100%);padding:24px 28px;text-align:center;">
                <h1 style="margin:0;color:#ffffff;font-size:22px;font-weight:700;">پشتیبانی بیلیتیکو</h1>
                <p style="margin:6px 0 0;color:#e0f2fe;font-size:13px;">کد پیگیری پیام: <span dir="ltr" style="font-family:monospace;font-weight:700;">{safe_ref}</span></p>
              </td>
            </tr>
            <tr>
              <td style="padding:28px;">
                <p style="margin:0 0 12px;font-size:15px;line-height:1.8;">سلام <strong>{safe_name}</strong> عزیز،</p>
                <p style="margin:0 0 16px;font-size:14px;line-height:1.8;color:#4b5563;">
                  پاسخ کارشناس پشتیبانی بیلیتیکو به پیام شما با موضوع <strong>«{safe_subject}»</strong>:
                </p>
                <div style="background-color:#f5f9fc;border:1px solid #c6e4f5;border-right:4px solid #1d91cc;border-radius:12px;padding:16px 18px;margin:0 0 20px;font-size:14px;line-height:1.9;color:#1f2937;">
                  {safe_reply}
                </div>
                <p style="margin:0;font-size:12px;line-height:1.7;color:#6b7280;">
                  پاسخ‌دهنده: <strong>{safe_admin}</strong>
                </p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""

    text_body = (
        f"سلام {user_name.strip() or 'کاربر گرامی'}،\n\n"
        f"پاسخ پشتیبانی بیلیتیکو به پیام {reference_code} ({subject.strip()}):\n\n"
        f"{reply_body.strip()}\n\n"
        f"پاسخ‌دهنده: {admin_name.strip() or 'تیم پشتیبانی بیلیتیکو'}"
    )

    await asyncio.to_thread(
        _send_resend_email_sync,
        to_email,
        email_subject,
        html_body,
        text_body,
    )
