# Description: This file was previously used to send email notifications for hot items found on Facebook Marketplace. It has been deprecated in favor of a more robust notification system, but the code is retained here for potential future use or reference.
# Date: 2026-04-23
# Author: Ace Ehrenhalt, Forked from Tanya Da Costa, Original PassiveBot by Harminder Nijjar)
# Version: Deprecated - v0.1.0

from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from dotenv import load_dotenv

load_dotenv()


def send_hot_item_email(hot_items: list[dict], query: str, city: str) -> bool:
    sender = os.getenv("GMAIL_SENDER", "")
    password = os.getenv("GMAIL_APP_PASSWORD", "")
    recipients = [item.strip() for item in os.getenv("EMAIL_RECIPIENTS", "").split(",") if item.strip()]

    if not sender or not password or not recipients:
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"🔥 {len(hot_items)} HOT Marketplace Item{'s' if len(hot_items) != 1 else ''} Found!"
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; max-width: 800px; margin: 0 auto;">
        <div style="background: linear-gradient(135deg, #ff4444, #ff6666); color: white; padding: 20px; text-align: center; border-radius: 8px; margin-bottom: 20px;">
            <h1 style="margin: 0; font-size: 28px;">🔥 HOT ITEMS ALERT! 🔥</h1>
            <p style="margin: 10px 0 0 0; font-size: 16px;">Found {len(hot_items)} hot item{'s' if len(hot_items) != 1 else ''} in {city} for "{query}"</p>
            <p style="margin: 5px 0 0 0; font-size: 14px; opacity: 0.9;">{datetime.now().strftime('%B %d, %Y at %I:%M %p')}</p>
        </div>
    """

    text_content = [
        "HOT ITEMS ALERT!",
        "",
        f'Found {len(hot_items)} hot item{"s" if len(hot_items) != 1 else ""} in {city} for "{query}"',
        datetime.now().strftime("%B %d, %Y at %I:%M %p"),
        "",
    ]

    for item in hot_items:
        listing_url = item.get("link") or item.get("listing_url") or ""
        if listing_url.startswith("/"):
            listing_url = f"https://www.facebook.com{listing_url}"
        elif listing_url and not listing_url.startswith("http"):
            listing_url = f"https://www.facebook.com/{listing_url.lstrip('/')}"

        title = item.get("title", "Marketplace item")
        image = item.get("image") or item.get("image_url") or ""

        html_content += f"""
        <div style="border: 3px solid #ff4444; border-radius: 12px; padding: 20px; margin: 15px 0; background: #fff9f9;">
            <div style="display: inline-block; background: #ff4444; color: white; padding: 4px 12px; border-radius: 20px; font-size: 12px; font-weight: bold; margin-bottom: 10px;">🔥 HOT ITEM</div>
            <h2 style="color: #333; margin: 10px 0;">🔥 {title}</h2>
            <div style="text-align: center; margin: 15px 0;">
                <a href="{listing_url}" target="_blank" style="text-decoration: none;">
                    <img src="{image}" style="max-width: 100%; max-height: 300px; border-radius: 8px; cursor: pointer; border: 2px solid #ff4444;" alt="{title}">
                </a>
            </div>
            <div style="text-align: center; margin-top: 15px;">
                <a href="{listing_url}" target="_blank" style="background: #ff4444; color: white; padding: 12px 24px; text-decoration: none; border-radius: 25px; font-weight: bold; display: inline-block;">VIEW ON FACEBOOK →</a>
            </div>
        </div>
        """

        text_content.extend(
            [
                f"🔥 HOT ITEM: {title}",
                f"Link: {listing_url}",
                f"Image: {image}",
                "",
            ]
        )

    html_content += """
    <div style="text-align: center; padding: 20px; background: #f8f8f8; border-radius: 8px; margin-top: 20px; color: #666;">
        <p style="margin: 0; font-size: 14px;">This alert was sent by DingBot Facebook Scraper</p>
        <p style="margin: 5px 0 0 0; font-size: 12px;">Hot items are suggested results with Facebook's "Just listed" indicator</p>
    </div>
    </body>
    </html>
    """
    text_content.extend(["---", "This alert was sent by DingBot Facebook Scraper"])

    msg.attach(MIMEText("\n".join(text_content), "plain"))
    msg.attach(MIMEText(html_content, "html"))

    context = ssl.create_default_context()
    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls(context=context)
        server.login(sender, password)
        server.send_message(msg)
    return True
