import unittest
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.monitoring_queue import MonitoringQueue
from app.models.notification_queue import NotificationQueue
from app.models.price_history import PriceHistory
from app.models.product import Product
from app.models.user import User
from app.models.user_product import UserProduct
from app.scheduler.worker import MonitoringWorker


class MonitoringWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        self.Session = sessionmaker(bind=self.engine)
        Base.metadata.create_all(self.engine)
        self.session = self.Session()

    def tearDown(self) -> None:
        self.session.close()
        Base.metadata.drop_all(self.engine)

    def _enqueue_monitoring_job(self, product_id: int) -> None:
        if self.session.query(UserProduct).filter(UserProduct.product_id == product_id).first() is None:
            user = User(telegram_id=f"u{product_id}", username=f"u{product_id}")
            self.session.add(user)
            self.session.flush()
            self.session.add(UserProduct(user_id=user.id, product_id=product_id))
        self.session.add(MonitoringQueue(product_id=product_id, status="pending"))
        self.session.commit()

    def test_worker_skips_products_without_active_monitors(self) -> None:
        product = Product(asin="ORPHAN1", title="Sem usuarios")
        self.session.add(product)
        self.session.flush()
        self.session.add(MonitoringQueue(product_id=product.id, status="pending"))
        self.session.commit()

        with patch("app.scheduler.worker.UpdateService") as update_cls:
            worker = MonitoringWorker(session_factory=lambda: self.session, batch_size=10)
            results = worker.run_once()

        update_cls.return_value.update_products.assert_called_once_with([])
        self.assertEqual([r["status"] for r in results], ["no_active_monitors"])
        queue_item = self.session.query(MonitoringQueue).first()
        self.assertEqual(queue_item.status, "skipped")

    def test_worker_updates_product_and_sends_notification_on_drop(self) -> None:
        product = Product(asin="6528101965", title="Livro Teste")
        user = User(telegram_id="1", username="teste")
        self.session.add_all([product, user])
        self.session.flush()
        self.session.add(UserProduct(user_id=user.id, product_id=product.id))
        self.session.add(PriceHistory(product_id=product.id, price=Decimal("50.00")))
        self.session.commit()
        self._enqueue_monitoring_job(product.id)

        mocked_response = {
            "itemsResult": {
                "items": [
                    {
                        "asin": "6528101965",
                        "detailPageURL": "https://example.com",
                        "itemInfo": {"title": {"displayValue": "Livro Atualizado"}},
                        "images": {"primary": {"large": {"url": "https://img.test"}}},
                        "offersV2": {"listings": [{"price": {"amount": 40.00}}]},
                    }
                ]
            }
        }

        with patch("app.services.update_service.AmazonClient.get_items", return_value=mocked_response), patch(
            "app.services.notification_service.requests.post"
        ) as mock_post, patch("app.scheduler.worker.send_monitoring_execution_report"):
            mock_post.return_value.content = b'{"ok": true}'
            mock_post.return_value.json.return_value = {"ok": True}
            results = MonitoringWorker(self.Session, batch_size=5).drain_pending()

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "updated")
        self.assertTrue(results[0]["drop_detected"])
        self.assertEqual(results[0]["notifications_queued"], 1)
        self.assertEqual(results[0]["title"], "Livro Atualizado")
        self.assertEqual(results[0]["previous_price"], 50.0)
        self.assertEqual(results[0]["price"], 40.0)
        self.assertEqual(results[0]["drop_amount"], 10.0)
        self.assertEqual(results[0]["drop_percentage"], 20.0)
        self.assertEqual(self.session.query(PriceHistory).count(), 2)
        self.assertEqual(self.session.query(NotificationQueue).count(), 1)
        self.assertEqual(self.session.query(MonitoringQueue).first().status, "completed")
        mock_post.assert_not_called()

    def test_worker_updates_product_without_notification_when_price_rises(self) -> None:
        product = Product(asin="6528101965", title="Livro Teste")
        self.session.add(product)
        self.session.flush()
        self.session.add(PriceHistory(product_id=product.id, price=Decimal("40.00")))
        self.session.commit()
        self._enqueue_monitoring_job(product.id)

        mocked_response = {
            "itemsResult": {
                "items": [
                    {
                        "asin": "6528101965",
                        "detailPageURL": "https://example.com",
                        "itemInfo": {"title": {"displayValue": "Livro Atualizado"}},
                        "offersV2": {"listings": [{"price": {"amount": 45.00}}]},
                    }
                ]
            }
        }

        with patch("app.services.update_service.AmazonClient.get_items", return_value=mocked_response), patch(
            "app.services.notification_service.requests.post"
        ) as mock_post, patch("app.scheduler.worker.send_monitoring_execution_report"):
            results = MonitoringWorker(self.Session, batch_size=5).drain_pending()

        self.assertEqual(results[0]["status"], "updated")
        self.assertFalse(results[0]["drop_detected"])
        self.assertEqual(results[0]["notifications_queued"], 0)
        self.assertEqual(self.session.query(MonitoringQueue).first().status, "completed")
        mock_post.assert_not_called()

    def test_worker_ignores_drops_smaller_than_four_reais(self) -> None:
        product = Product(asin="6528101965", title="Livro Teste")
        user = User(telegram_id="1", username="teste")
        self.session.add_all([product, user])
        self.session.flush()
        self.session.add(UserProduct(user_id=user.id, product_id=product.id))
        self.session.add(PriceHistory(product_id=product.id, price=Decimal("50.00")))
        self.session.commit()
        self._enqueue_monitoring_job(product.id)

        mocked_response = {
            "itemsResult": {
                "items": [
                    {
                        "asin": "6528101965",
                        "detailPageURL": "https://example.com",
                        "itemInfo": {"title": {"displayValue": "Livro Atualizado"}},
                        "offersV2": {"listings": [{"price": {"amount": 48.50}}]},
                    }
                ]
            }
        }

        with patch("app.services.update_service.AmazonClient.get_items", return_value=mocked_response):
            results = MonitoringWorker(self.Session, batch_size=5).drain_pending()

        self.assertEqual(results[0]["status"], "updated")
        self.assertFalse(results[0]["drop_detected"])
        self.assertEqual(results[0]["notifications_queued"], 0)
        self.assertEqual(self.session.query(NotificationQueue).count(), 0)

    def test_worker_requeues_job_when_batch_update_fails(self) -> None:
        product = Product(asin="6528101965", title="Livro Teste")
        self.session.add(product)
        self.session.commit()
        self._enqueue_monitoring_job(product.id)

        with patch("app.services.update_service.AmazonClient.get_items", side_effect=RuntimeError("amazon unavailable")):
            results = MonitoringWorker(self.Session, batch_size=5, max_retries=2).run_once()

        self.assertEqual(results[0]["status"], "requeued")
        queue_item = self.session.query(MonitoringQueue).first()
        self.assertEqual(queue_item.status, "pending")
        self.assertEqual(queue_item.retry_count, 1)

class MonitoringCycleReportTests(unittest.TestCase):
    """Um único relatório ao admin por execução do refresh_prices, não por requisição."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        self.Session = sessionmaker(bind=self.engine)
        Base.metadata.create_all(self.engine)

    def tearDown(self) -> None:
        Base.metadata.drop_all(self.engine)

    def test_drain_pending_sends_one_report_for_all_batches(self) -> None:
        session = self.Session()
        products = [Product(asin=f"ASIN{i}", title=f"Livro {i}") for i in range(3)]
        session.add_all(products)
        session.flush()
        for i, product in enumerate(products):
            user = User(telegram_id=f"u{i}", username=f"u{i}")
            session.add(user)
            session.flush()
            session.add(UserProduct(user_id=user.id, product_id=product.id))
            session.add(MonitoringQueue(product_id=product.id, status="pending"))
        session.commit()
        session.close()

        def fake_get_items(asins):
            return {"itemsResult": {"items": [{"asin": a, "offersV2": {"listings": [{"price": {"amount": 10.0}}]}} for a in asins]}}

        with patch("app.services.update_service.AmazonClient.get_items", side_effect=fake_get_items) as get_items, patch(
            "app.scheduler.worker.send_monitoring_execution_report"
        ) as send_report:
            MonitoringWorker(self.Session, batch_size=1).drain_pending()

        self.assertEqual(get_items.call_count, 3)
        send_report.assert_called_once()
        self.assertEqual(len(send_report.call_args.args[0]), 3)

    def test_run_forever_waits_for_queue_to_empty_and_reports_once(self) -> None:
        batch_1 = [
            {"product_id": 1, "asin": "A1", "status": "rate_limited", "drop_detected": False, "notifications_queued": 0},
            {"product_id": 2, "asin": "A2", "status": "updated", "drop_detected": False, "notifications_queued": 0},
        ]
        batch_2 = [{"product_id": 3, "asin": "A3", "status": "updated", "drop_detected": True, "notifications_queued": 2}]
        retry = [{"product_id": 1, "asin": "A1", "status": "updated", "drop_detected": False, "notifications_queued": 0}]

        worker = MonitoringWorker(self.Session, batch_size=2)
        with patch("app.scheduler.worker.WorkerLockService") as lock_cls, patch(
            "app.scheduler.worker.send_monitoring_execution_report"
        ) as send_report, patch("app.scheduler.worker.time.sleep"), patch.object(
            worker, "_reset_stuck_processing_jobs", return_value=0
        ), patch.object(
            worker, "run_once", side_effect=[batch_1, batch_2, [], retry, []]
        ), patch.object(
            # 1º vazio: ainda há um retry agendado; 2º vazio: fila concluída.
            worker, "_has_unfinished_jobs", side_effect=[True, False]
        ):
            lock_cls.return_value.acquire.return_value = True
            lock_cls.return_value.refresh.side_effect = [True] * 5 + [False]
            worker.run_forever()

        send_report.assert_called_once()
        reported = {r["product_id"]: r["status"] for r in send_report.call_args.args[0]}
        self.assertEqual(reported, {1: "updated", 2: "updated", 3: "updated"})

    def test_has_unfinished_jobs_counts_delayed_retries(self) -> None:
        from datetime import timedelta

        from app.scheduler.monitoring_queue import MonitoringQueueService
        from app.utils.datetime_utc import utc_now

        session = self.Session()
        service = MonitoringQueueService(session)
        self.assertFalse(service.has_unfinished_jobs())

        session.add(MonitoringQueue(product_id=1, status="pending", available_at=utc_now() + timedelta(seconds=30)))
        session.commit()
        self.assertEqual(service.claim_pending_jobs(10), [])
        self.assertTrue(service.has_unfinished_jobs())
        session.close()
