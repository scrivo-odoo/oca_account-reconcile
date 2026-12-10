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
        # A third currency: the books count 1 EUR = 0.5 GBP.
        cls.gbp = cls.env.ref("base.GBP")
        cls.gbp.active = True
        cls.env["res.currency.rate"].with_context(active_test=False).search(
            [("currency_id", "=", cls.gbp.id)]
        ).unlink()
        cls.env["res.currency.rate"].create(
            {
                "currency_id": cls.gbp.id,
                "name": time.strftime("%Y-06-01"),
                "rate": 0.5,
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

    def _line(self, amount, amount_currency=False, journal=None, foreign=None):
        journal = journal or self.bank_journal_euro
        statement = self.acc_bank_stmt_model.create(
            {
                "journal_id": journal.id,
                "date": time.strftime("%Y-07-15"),
                "name": "test",
            }
        )
        vals = {
            "name": "testLine",
            "journal_id": journal.id,
            "statement_id": statement.id,
            "amount": amount,
            "date": time.strftime("%Y-07-15"),
        }
        if amount_currency:
            vals.update(
                {
                    "amount_currency": amount_currency,
                    "foreign_currency_id": getattr(foreign, "id", foreign)
                    or self.currency_usd_id,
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

    # A journal in a currency that is not the one of the company: the statement
    # gives three amounts (operation, journal, company) and every currency of
    # the three is counted at the rates of the line.

    def test_a_part_payment_of_a_bill_in_the_currency_of_the_journal(self):
        # Company EUR, journal USD, operation EUR: -150 USD for -100 EUR.
        bill = self._bill("in_invoice", 300, self.currency_usd_id)
        line = self._line(-150, -100, self.bank_journal_usd, self.currency_euro_id)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "partial")
        self.assertEqual(bill.amount_residual, 150.0)

    def test_a_bill_in_the_company_currency_with_a_journal_in_another_currency(self):
        bill = self._bill("in_invoice", 100, self.currency_euro_id)
        line = self._line(-150, -100, self.bank_journal_usd, self.currency_euro_id)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [100.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "paid")

    def test_what_is_left_of_a_line_of_a_journal_in_another_currency(self):
        bill = self._bill("in_invoice", 90, self.currency_usd_id)
        line = self._line(-150, -100, self.bank_journal_usd, self.currency_euro_id)
        counterpart, suspense, _can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [90.0])
        self.assertEqual([row["currency_amount"] for row in suspense], [40.0])

    def test_a_bill_in_the_currency_of_the_journal_with_a_third_currency(self):
        # Company EUR, journal USD, operation GBP: -150 USD for -100 GBP.
        bill = self._bill("in_invoice", 300, self.currency_usd_id)
        line = self._line(-150, -100, self.bank_journal_usd, self.gbp)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [150.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "partial")
        self.assertEqual(bill.amount_residual, 150.0)

    def test_a_bill_in_the_currency_of_the_operation_with_a_third_currency(self):
        bill = self._bill("in_invoice", 300, self.gbp.id)
        line = self._line(-150, -100, self.bank_journal_usd, self.gbp)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["currency_amount"] for row in counterpart], [100.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)

    def test_a_bill_in_the_company_currency_with_a_third_currency(self):
        # The line is booked at -75 EUR (-150 USD at the rate of the books).
        bill = self._bill("in_invoice", 300, self.currency_euro_id)
        line = self._line(-150, -100, self.bank_journal_usd, self.gbp)
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [75.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)

    def test_a_late_rate_does_not_move_what_a_line_of_the_journal_pays(self):
        # The line is booked at -75 EUR; a rate that comes later says 1 EUR = 4 USD.
        bill = self._bill("in_invoice", 300, self.currency_euro_id)
        line = self._line(-150, journal=self.bank_journal_usd)
        self.env["res.currency.rate"].create(
            {
                "currency_id": self.currency_usd_id,
                "name": time.strftime("%Y-07-14"),
                "rate": 4.0,
            }
        )
        counterpart, suspense, can_reconcile = self._pay(line, bill)
        self.assertEqual([row["amount"] for row in counterpart], [75.0])
        self.assertEqual(suspense, [])
        self.assertTrue(can_reconcile)

    def test_a_manual_amount_in_currency_stays_at_the_rate_of_the_books(self):
        # The line is 150 EUR for 100 USD, the books count 1 EUR = 2 USD: a
        # person who types 40 USD gets 20 EUR, not the 60 EUR of the line.
        line = self._line(150, 100)
        receivable = self.company_data["default_account_receivable"]
        expense = self.company_data["default_account_expense"]
        with Form(line, view=VIEW) as form:
            form.manual_reference = "reconcile_auxiliary;1"
            form.manual_account_id = receivable
            form.manual_amount_in_currency = -40
            form.manual_reference = "reconcile_auxiliary;2"
            form.manual_account_id = expense
            self.assertTrue(form.can_reconcile)
        line.reconcile_bank_line()
        entry = line.line_ids.filtered(lambda row: row.account_id == receivable)
        self.assertEqual(entry.amount_currency, -40)
        self.assertEqual(entry.balance, -20)

    def test_a_conversion_is_the_one_of_the_statement_reconciliation_of_odoo(self):
        eur = self.env.ref("base.EUR")
        usd = self.env.ref("base.USD")
        gbp = self.gbp
        # (journal, currency of the operation, [(from, to, amount of Odoo asked)])
        # Odoo gives the company and the operation amount of a counterpart, not the
        # one of the journal, so the pairs that end in the journal are not here.
        cases = (
            (
                self.bank_journal_euro,
                usd,
                [(usd, eur, "balance"), (eur, usd, "amount_currency")],
            ),
            (self.bank_journal_usd, eur, [(usd, eur, "balance")]),
            (
                self.bank_journal_usd,
                gbp,
                [
                    (gbp, eur, "balance"),
                    (usd, eur, "balance"),
                    (usd, gbp, "amount_currency"),
                    (eur, gbp, "amount_currency"),
                ],
            ),
        )
        for journal, operation, pairs in cases:
            line = self._line(150, 100, journal, operation)
            for source, target, key in pairs:
                for amount in (100.0, 37.0, 250.0):
                    if source == eur:
                        core = line._prepare_counterpart_amounts_using_st_line_rate(
                            source, amount, amount
                        )
                    else:
                        core = line._prepare_counterpart_amounts_using_st_line_rate(
                            source, 0.0, amount
                        )
                    got = line._convert_reconcile_amount(
                        amount, source, target, line.date
                    )
                    self.assertEqual(
                        got,
                        core[key],
                        f"{journal.currency_id.name or 'EUR'} journal, "
                        f"{operation.name} operation, {amount} {source.name} "
                        f"to {target.name}",
                    )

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
