from __future__ import annotations

from app.services.monitoring_execution_report_service import build_monitoring_execution_report


def test_report_with_drops_is_a_short_summary():
    results = [
        {
            "product_id": 1,
            "asin": "B001",
            "title": "Livro de exemplo",
            "status": "updated",
            "price": 49.90,
            "previous_price": 59.90,
            "drop_amount": 10.00,
            "drop_percentage": 16.69,
            "drop_detected": True,
            "notifications_queued": 3,
        },
        {"product_id": 2, "asin": "B002", "status": "updated", "price": 29.90, "drop_detected": False, "notifications_queued": 0},
        {
            "product_id": 3,
            "asin": "B003",
            "title": "Outro livro",
            "status": "updated",
            "price": 19.90,
            "previous_price": 25.00,
            "drop_percentage": 20.40,
            "drop_detected": True,
            "notifications_queued": 2,
        },
    ]

    report = build_monitoring_execution_report(results)

    assert report.startswith("📊 Monitoramento: 3 produtos verificados\n")
    assert "🔥 2 promoções · 📬 5 alertas" in report
    assert "• Livro de exemplo: R$ 59,90 → R$ 49,90 (−17%) · 3 alertas" in report
    assert "• Outro livro: R$ 25,00 → R$ 19,90 (−20%) · 2 alertas" in report
    assert "B002" not in report
    assert "Jobs" not in report
    assert "Tempo de execução" not in report
    assert "falha" not in report


def test_report_without_drops():
    results = [
        {"product_id": 1, "asin": "B001", "status": "updated", "price": 49.90, "drop_detected": False, "notifications_queued": 0},
        {"product_id": 2, "asin": "B002", "status": "updated", "price": 29.90, "drop_detected": False, "notifications_queued": 0},
    ]

    report = build_monitoring_execution_report(results)

    assert report == "📊 Monitoramento: 2 produtos verificados\n❄️ Nenhuma promoção"


def test_report_flags_failures_inline():
    results = [
        {"product_id": 1, "asin": "B001", "status": "updated", "drop_detected": False, "notifications_queued": 0},
        {"product_id": 2, "asin": "B002", "status": "failed", "drop_detected": False, "notifications_queued": 0},
        {"product_id": 3, "asin": None, "status": "missing_product", "drop_detected": False, "notifications_queued": 0},
        {"product_id": 4, "asin": "B004", "status": "no_active_monitors", "drop_detected": False, "notifications_queued": 0},
    ]

    report = build_monitoring_execution_report(results)

    assert report.startswith("📊 Monitoramento: 4 produtos verificados (⚠️ 1 com falha)")


def test_report_truncates_long_promotion_lists():
    results = [
        {
            "product_id": i,
            "asin": f"B{i:03}",
            "title": "Um título bem comprido de livro para encher a mensagem " * 2,
            "status": "updated",
            "price": 10.0,
            "previous_price": 20.0,
            "drop_percentage": 50.0,
            "drop_detected": True,
            "notifications_queued": 1,
        }
        for i in range(200)
    ]

    report = build_monitoring_execution_report(results)

    assert len(report) < 4096
    assert "… e mais" in report
