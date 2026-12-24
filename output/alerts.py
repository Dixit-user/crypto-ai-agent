"""Telegram / Discord / email alert delivery (fail-silent when unconfigured)."""
from __future__ import annotations

import asyncio
import smtplib
from email.mime.text import MIMEText
from typing import Any

import aiohttp

from config.settings import settings
from utils.logger import logger

_TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"


class AlertManager:
    def __init__(self, config: Any = settings) -> None:
        self.config = config
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    @staticmethod
    def _inr(value: Any, rate: float) -> str:
        return f"₹{float(value or 0.0) * rate:,.2f}"

    @classmethod
    def format_signal(cls, signal: dict[str, Any]) -> str:
        entry = signal.get("entry_zone", {})
        text = (
            f"🚀 *{signal.get('symbol')} {signal.get('direction')}* ({signal.get('strategy_type')})\n"
            f"Entry: {entry.get('min', 0):.4f} – {entry.get('max', 0):.4f}\n"
            f"SL: {signal.get('stop_loss', 0):.4f} | T1: {signal.get('target_1', 0):.4f} | T2: {signal.get('target_2', 0):.4f}\n"
            f"R:R 1:{signal.get('risk_reward', 0):.2f} | TQS: {signal.get('tqs_score', 0)} | "
            f"Prob: {signal.get('probability_pct', 0)}%\n"
            f"Size: {signal.get('position_size_usdt', 0):.2f} USDT | Leverage: {signal.get('leverage', 0)}x\n"
        )
        if str(getattr(settings, "DISPLAY_CURRENCY", "INR")).upper() == "INR":
            rate = float(getattr(settings, "USD_INR_RATE", 88.0) or 88.0)
            text += (
                f"💱 ≈ {cls._inr(entry.get('min', 0), rate)} – {cls._inr(entry.get('max', 0), rate)} "
                f"| SL {cls._inr(signal.get('stop_loss'), rate)} | T1 {cls._inr(signal.get('target_1'), rate)} "
                f"| T2 {cls._inr(signal.get('target_2'), rate)} @ ₹{rate:,.2f}/USDT\n"
            )
        return text + f"💡 {signal.get('reasoning', '')}"

    async def send_telegram(self, text: str, parse_mode: str | None = "Markdown") -> bool:
        token, chat = self.config.TELEGRAM_BOT_TOKEN, self.config.TELEGRAM_CHAT_ID
        if not token or not chat:
            return False
        session = await self._get_session()
        payload: dict[str, Any] = {"chat_id": chat, "text": text}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            async with session.post(_TELEGRAM_URL.format(token=token), json=payload) as response:
                if response.status != 200:
                    logger.warning(f"Telegram alert failed: {response.status} {await response.text()[:200]}")
                    return False
                return True
        except aiohttp.ClientError as exc:
            logger.warning(f"Telegram alert error: {exc}")
            return False

    async def send_discord(self, signal: dict[str, Any]) -> bool:
        url = self.config.DISCORD_WEBHOOK_URL
        if not url:
            return False
        session = await self._get_session()
        payload = {
            "username": "Scalping Agent",
            "embeds": [{
                "title": f"{signal.get('symbol')} {signal.get('direction')} · TQS {signal.get('tqs_score', 0)}",
                "description": signal.get("reasoning", ""),
                "fields": [
                    {"name": "Strategy", "value": str(signal.get("strategy_type")), "inline": True},
                    {"name": "Entry", "value": f"{signal.get('entry_zone', {}).get('min', 0):.4f} – "
                                              f"{signal.get('entry_zone', {}).get('max', 0):.4f}", "inline": True},
                    {"name": "SL / T1 / T2", "value": f"{signal.get('stop_loss', 0):.4f} / "
                                                      f"{signal.get('target_1', 0):.4f} / "
                                                      f"{signal.get('target_2', 0):.4f}", "inline": False},
                    {"name": "Probability", "value": f"{signal.get('probability_pct', 0)}%", "inline": True},
                ],
                "color": 3066993 if signal.get("direction") == "LONG" else 15158332,
            }],
        }
        try:
            async with session.post(url, json=payload) as response:
                return response.status in (200, 204)
        except aiohttp.ClientError as exc:
            logger.warning(f"Discord alert error: {exc}")
            return False

    # ------------------------------------------------------------------ #
    # Execution / safety event alerts (plain text to avoid Markdown issues)
    # ------------------------------------------------------------------ #
    async def notify_telegram_text(self, text: str) -> bool:
        """Send a plain-text operational alert to Telegram (no-op if unset)."""
        return await self.send_telegram(text, parse_mode=None)

    async def notify_trade_fill(self, fill: dict[str, Any]) -> bool:
        pnl = fill.get("realized_pnl")
        pnl_text = f" | realized PnL: {float(pnl):+.4f} USDT" if pnl is not None else ""
        text = (
            "TRADE FILL\n"
            f"Symbol: {fill.get('symbol', '?')}\n"
            f"Side: {fill.get('side', '?')} | Role: {fill.get('role', '?')}\n"
            f"Status: {fill.get('status', '?')} | Qty: {fill.get('filled_qty', fill.get('quantity', 0))}\n"
            f"Avg price: {fill.get('avg_price', fill.get('price', 0))}"
            f"{pnl_text}\n"
            f"ClientOrderId: {fill.get('client_order_id', fill.get('newClientOrderId', ''))}"
        )
        return await self.notify_telegram_text(text)

    async def notify_order_rejection(self, order: dict[str, Any], reason: str = "") -> bool:
        text = (
            "ORDER REJECTED\n"
            f"Symbol: {order.get('symbol', '?')} | Side: {order.get('side', '?')}\n"
            f"Type: {order.get('type', '?')} | Role: {order.get('role', '?')}\n"
            f"ClientOrderId: {order.get('client_order_id', order.get('newClientOrderId', ''))}\n"
            f"Reason: {reason or order.get('reason', 'unknown')}"
        )
        return await self.notify_telegram_text(text)

    async def notify_websocket_disconnect(self, stream: str, reason: Any,
                                          attempt: int = 0) -> bool:
        text = (
            "WEBSOCKET DISCONNECTED\n"
            f"Stream: {stream}\n"
            f"Reason: {reason}\n"
            f"Reconnect attempt: {attempt}"
        )
        return await self.notify_telegram_text(text)

    async def notify_rate_limit(self, status: int, endpoint: str = "",
                                retry_after: float | None = None) -> bool:
        text = (
            "BINANCE RATE LIMIT\n"
            f"HTTP status: {status}\n"
            f"Endpoint: {endpoint or 'unknown'}\n"
            f"Retry after: {retry_after if retry_after is not None else 'unspecified'}s"
        )
        return await self.notify_telegram_text(text)

    async def notify_risk_lock(self, reason: str, locked_until: Any = None) -> bool:
        text = (
            "SAFETY LOCK ACTIVATED\n"
            f"Reason: {reason}\n"
            f"Locked until: {locked_until or '24h from now'}\n"
            "Open orders cancelled and open positions flattened."
        )
        return await self.notify_telegram_text(text)

    async def notify_reconciliation(self, report: dict[str, Any]) -> bool:
        text = (
            "EXECUTION RECONCILIATION\n"
            f"Positions: +{report.get('positions_added', 0)} / -{report.get('positions_removed', 0)} "
            f"({report.get('exchange_positions', 0)} on exchange)\n"
            f"Orders: +{report.get('orders_added', 0)} / -{report.get('orders_removed', 0)}\n"
            f"Warnings: {report.get('warnings', [])}"
        )
        return await self.notify_telegram_text(text)

    async def notify_signal(self, signal: dict[str, Any]) -> None:
        text = self.format_signal(signal)
        tasks = [self.send_discord(signal)]
        if int(signal.get("tqs_score", 0)) >= int(self.config.TELEGRAM_MIN_TQS):
            tasks.append(self.send_telegram(text))
        await asyncio.gather(*tasks, return_exceptions=True)

    async def send_email_summary(self, stats: dict[str, Any], subject: str | None = None) -> bool:
        if not self.config.EMAIL_ENABLED or not self.config.EMAIL_USER or not self.config.EMAIL_TO:
            return False
        body = "\n".join(f"{key}: {value}" for key, value in stats.items())
        message = MIMEText(body)
        message["Subject"] = subject or f"{self.config.APP_NAME} - Daily Performance"
        message["From"] = self.config.EMAIL_USER
        message["To"] = self.config.EMAIL_TO
        try:
            with smtplib.SMTP(self.config.EMAIL_SMTP_HOST, self.config.EMAIL_SMTP_PORT, timeout=15) as client:
                client.starttls()
                client.login(self.config.EMAIL_USER, self.config.EMAIL_PASSWORD)
                client.send_message(message)
            return True
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning(f"Email summary failed: {exc}")
            return False


__all__ = ["AlertManager"]
