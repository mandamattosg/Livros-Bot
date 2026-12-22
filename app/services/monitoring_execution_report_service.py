from __future__ import annotations

from typing import Any

from app.services.admin_alert_service import send_admin_alert

TELEGRAM_SAFE_LENGTH = 3900
SKIPPED_STATUSES = {"missing_product", "skipped", "no_active_monitors"}


def _format_brl(value: float) -> str:
    formatted = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {formatted}"


def _format_promotion(result: dict[str, Any]) -> str:
    title = " ".join(str(result.get("title") or "").split())
    label = title or result.get("asin") or f"produto #{result.get('product_id', '?')}"
    if len(label) > 50:
        label = f"{label[:47]}..."

    alerts = result.get("notifications_queued", 0)
    previous_price = result.get("previous_price")
    current_price = result.get("price")
    if previous_price is None or current_price is None:
        return f"• {label} · {alerts} alertas"

    price_text = f"{_format_brl(float(previous_price))} → {_format_brl(float(current_price))}"
    drop_percentage = result.get("drop_percentage")
    if drop_percentage is not None:
        price_text += f" (−{float(drop_percentage):.0f}%)"
    return f"• {label}: {price_text} · {alerts} alertas"


def build_monitoring_execution_report(results: list[dict[str, Any]]) -> str:
    """Resumo curto de uma execução do refresh_prices (todos os lotes): produtos, promoções e alertas."""

    promotions = [r for r in results if r.get("drop_detected", False)]
    total_alerts = sum(r.get("notifications_queued", 0) for r in results)
    failed = sum(1 for r in results if r.get("status") not in {"updated", *SKIPPED_STATUSES})

    message = f"📊 Monitoramento: {len(results)} produtos verificados"
    if failed:
        message += f" (⚠️ {failed} com falha)"

    if not promotions:
        return message + "\n❄️ Nenhuma promoção"

    message += f"\n🔥 {len(promotions)} promoções · 📬 {total_alerts} alertas\n"
    omitted = 0
    for result in promotions:
        line = _format_promotion(result)
        if len(message) + len(line) + 1 > TELEGRAM_SAFE_LENGTH:
            omitted += 1
            continue
        message += f"\n{line}"
    if omitted:
        message += f"\n… e mais {omitted}"
    return message


def send_monitoring_execution_report(results: list[dict[str, Any]]) -> bool:
    """Envia ao admin uma única mensagem de resumo da execução."""

    if not results:
        return False
    return send_admin_alert(build_monitoring_execution_report(results))
