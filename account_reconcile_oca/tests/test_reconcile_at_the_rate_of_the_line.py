# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""A statement line that names the currency of the operation closes an entry in
the currency of the company at the rate of the line, as the statement
reconciliation of Odoo does, not at the rate of the books."""

import time

from odoo.tests import Form, tagged

from .test_bank_account_reconcile import TestAccountReconciliationCommon

VIEW = "account_reconcile_oca.bank_statement_line_form_reconcile_view"


@tagged("post_install", "-at_install")
class TestReconcileAtTheRateOfTheLine(TestAccountReconciliationCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The books count 1 EUR = 2 USD. The bank gave 150 EUR for 100 USD.
        cls.env["res.currency.rate"].with_context(active_test=False).search(
            [("currency_id", "=", cls.currency_usd_id)]
        ).unlink()
        cls.env["res.currency.rate"].create(
            {
                "currency_id": cls.currency_usd_id,
                "name": time.strftime("%Y-06-01"),
                "rate": 2.0,
            }
        )

    def _bill(self, move_type, amount, currency_id):
        return self._create_invoice(
            move_type=move_type,
            invoice_amount=amount,
            currency_id=currency_id,
            date_invoice=time.strftime("%Y-06-15"),
            auto_validate=True,
        )

    def _line(self, amount, amount_currency=False):
        statement = self.acc_bank_stmt_model.create(
            {
                "journal_id": self.bank_journal_euro.id,
                "date": time.strftime("%Y-07-15"),
                "name": "test",
            }
        )
        vals = {
            "name": "testLine",
            "journal_id": self.bank_journal_euro.id,
            "statement_id": statement.id,
            "amount": amount,
            "date": time.strftime("%Y-07-15"),
        }
        if amount_currency:
            vals.update(
                {
                    "amount_currency": amount_currency,
                    "foreign_currency_id": self.currency_usd_id,
                }
            )
        return self.acc_bank_stmt_line_model.create(vals)

    def _pay(self, line, bill):
        """Select the open entry of the bill on the line, as the screen does."""
        account_type = (
            "asset_receivable"
            if bill.move_type == "out_invoice"
            else "liability_payable"
        )
        with Form(line, view=VIEW) as form:
            form.add_account_move_line_id = bill.line_ids.filtered(
                lambda entry: entry.account_id.account_type == account_type
            )
            data = form.reconcile_data_info["data"]
            can_reconcile = form.can_reconcile
        counterpart = [row for row in data if row.get("counterpart_line_ids")]
        suspense = [row for row in data if row["kind"] == "suspense"]
        return counterpart, suspense, can_reconcile

    def test_a_bill_in_the_company_currency_is_closed_whole(self):
        bill = self._bill("in_invoice", 150, self.currency_euro_id)
        line = self._line(-150, -100)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "paid")

    def test_a_receipt_closes_an_invoice_in_the_company_currency(self):
        invoice = self._bill("out_invoice", 150, self.currency_euro_id)
        line = self._line(150, 100)
        counterpart, suspense, can_reconcile = self._pay(line, invoice)
        self.assertEqual([row["amount"] for row in counterpart], [-150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(invoice.payment_state, "paid")

    def test_the_counterpart_is_not_more_than_the_bill(self):
        bill = self._bill("in_invoice", 90, self.currency_euro_id)
        line = self._line(-150, -100)
        counterpart, suspense, _can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [90.0])
        self.assertEqual([row["amount"] for row in suspense], [60.0])

    def test_a_part_payment_leaves_the_rest_of_the_bill_open(self):
        bill = self._bill("in_invoice", 300, self.currency_euro_id)
        line = self._line(-150, -100)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "partial")
        self.assertEqual(bill.amount_residual, 150.0)

    def test_what_is_left_on_the_suspense_account_is_counted_at_the_rate_of_the_line(
        self,
    ):
        bill = self._bill("in_invoice", 90, self.currency_euro_id)
        line = self._line(-150, -100)
        _counterpart, suspense, _can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in suspense], [40.0])

    def test_a_second_bill_takes_what_the_first_left_of_the_line(self):
        first = self._bill("in_invoice", 90, self.currency_euro_id)
        second = self._bill("in_invoice", 100, self.currency_euro_id)
        line = self._line(-150, -100)
        self._pay(line, first)
        counterpart, suspense, can_reconcile = self._pay(line, second)
        self.assertEqual(sorted(row["amount"] for row in counterpart), [60.0, 90.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)

    def test_a_part_payment_of_a_bill_in_the_currency_of_the_operation(self):
        bill = self._bill("in_invoice", 300, self.currency_usd_id)
        line = self._line(-150, -100)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [100.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "partial")
        self.assertEqual(bill.amount_residual, 200.0)

    def test_a_bill_in_the_currency_of_the_operation_is_closed(self):
        bill = self._bill("in_invoice", 100, self.currency_usd_id)
        line = self._line(-150, -100)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [100.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "paid")

    def test_a_line_without_a_currency_of_the_operation_is_closed_at_its_amount(self):
        bill = self._bill("in_invoice", 150, self.currency_euro_id)
        line = self._line(-150)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "paid")
