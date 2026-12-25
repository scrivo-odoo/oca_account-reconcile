# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""A statement line is closed on its own against an open invoice only when it pays what the invoice still owes.

The automatic reconciliation finds the invoice whose number, reference or payment reference contains the text of the line, and the sign agrees. A short text
can then name an invoice the line only partly pays (or an unrelated one). The line is closed by itself only when its amount is what the invoice owes;
otherwise it stays open and the invoice stays in the data of the line as the suggestion the person accepts or not."""

import time

from odoo.tests import tagged

from .test_bank_account_reconcile import TestAccountReconciliationCommon


@tagged("post_install", "-at_install")
class TestAutoReconcileInvoiceSum(TestAccountReconciliationCommon):
    def _bill(self, amount=100, currency_id=None):
        return self.create_invoice(
            currency_id=currency_id or self.currency_euro_id,
            invoice_amount=amount,
            move_type="in_invoice",
        )

    def _import(self, amount, text, partner=None, foreign=None):
        """A line as an import makes it: the automatic reconciliation runs when it is created.

        `foreign` is the amount in the currency of the document, when the line has one."""
        statement = self.acc_bank_stmt_model.create(
            {
                "journal_id": self.bank_journal_euro.id,
                "date": time.strftime("%Y-07-15"),
                "name": "import",
            }
        )
        values = {"partner_id": partner.id} if partner else {}
        if foreign:
            values.update(
                {
                    "foreign_currency_id": self.currency_usd_id,
                    "amount_currency": foreign,
                }
            )
        return self.acc_bank_stmt_line_model.create(
            {
                **values,
                "name": text,
                "payment_ref": text,
                "journal_id": self.bank_journal_euro.id,
                "statement_id": statement.id,
                "amount": amount,
                "date": time.strftime("%Y-07-15"),
            }
        )

    def _suggested(self, line, bill):
        payable = bill.line_ids.filtered(
            lambda row: row.account_id.account_type == "liability_payable"
        )
        return any(
            entry.get("kind") == "other" and entry.get("id") == payable.id
            for entry in line.reconcile_data_info.get("data", [])
        )

    def test_a_line_that_pays_less_than_the_bill_is_left_open_and_the_bill_is_suggested(
        self,
    ):
        bill = self._bill(100)
        line = self._import(-40, bill.name)
        self.assertFalse(line.is_reconciled)
        self.assertEqual(bill.payment_state, "not_paid")
        self.assertEqual(bill.amount_residual, 100)
        self.assertTrue(self._suggested(line, bill))

    def test_a_line_that_pays_what_the_bill_owes_is_closed_on_its_own(self):
        bill = self._bill(100)
        line = self._import(-100, bill.name)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_a_line_that_pays_more_than_the_bill_is_left_open(self):
        # with a partner on the line the old code closed the bill and put the rest on the
        # account of the partner
        bill = self._bill(100)
        line = self._import(-150, bill.name, partner=bill.partner_id)
        self.assertFalse(line.is_reconciled)
        self.assertEqual(bill.payment_state, "not_paid")

    def test_a_line_in_the_currency_of_the_bill_pays_it_when_the_amounts_agree(self):
        bill = self._bill(100, currency_id=self.currency_usd_id)
        line = self._import(-50, bill.name, foreign=-100)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_a_line_whose_currency_is_not_the_currency_of_the_bill_is_left_open(self):
        # 50 EUR is 100 USD at the rate of the test: the old code closed the bill at the rate
        bill = self._bill(100, currency_id=self.currency_usd_id)
        line = self._import(-50, bill.name)
        self.assertFalse(line.is_reconciled)
        self.assertEqual(bill.payment_state, "not_paid")

    def test_two_lines_of_one_import_that_name_the_same_bill_close_it_once(self):
        # a payment that went twice: both lines pay what the bill owes; the second one comes to a bill that the first has closed
        bill = self._bill(100)
        statement = self.acc_bank_stmt_model.create(
            {
                "journal_id": self.bank_journal_euro.id,
                "date": time.strftime("%Y-07-15"),
                "name": "import",
            }
        )
        values = {
            "name": bill.name,
            "payment_ref": bill.name,
            "journal_id": self.bank_journal_euro.id,
            "statement_id": statement.id,
            "amount": -100,
            "date": time.strftime("%Y-07-15"),
        }
        lines = self.acc_bank_stmt_line_model.create([values, dict(values)])
        self.assertEqual(len(lines.filtered("is_reconciled")), 1)
        self.assertEqual(bill.payment_state, "paid")

    def _import_lines(self, *lines):
        """Several lines in one import (one `create`): each is `(amount, text, partner, day)`; the lines are made in the order given."""
        statement = self.acc_bank_stmt_model.create(
            {
                "journal_id": self.bank_journal_euro.id,
                "date": time.strftime("%Y-07-15"),
                "name": "import",
            }
        )
        return self.acc_bank_stmt_line_model.create(
            [
                {
                    "name": text,
                    "payment_ref": text,
                    "journal_id": self.bank_journal_euro.id,
                    "statement_id": statement.id,
                    "amount": amount,
                    "partner_id": partner.id if partner else False,
                    "date": time.strftime("%Y-07-") + day,
                }
                for amount, text, partner, day in lines
            ]
        )

    def test_of_two_lines_that_pay_the_same_bill_the_one_of_its_partner_closes_it(self):
        bill = self._bill(100)
        without_partner, with_partner = self._import_lines(
            (-100, bill.name, None, "15"), (-100, bill.name, bill.partner_id, "15")
        )
        self.assertFalse(without_partner.is_reconciled)
        self.assertTrue(with_partner.is_reconciled)

    def test_of_two_lines_of_one_partner_that_pay_the_same_bill_the_earlier_day_closes_it(
        self,
    ):
        bill = self._bill(100)
        later, earlier = self._import_lines(
            (-100, bill.name, bill.partner_id, "20"),
            (-100, bill.name, bill.partner_id, "10"),
        )
        self.assertFalse(later.is_reconciled)
        self.assertTrue(earlier.is_reconciled)

    def test_a_line_that_was_given_a_bill_as_suggestion_loses_it_when_another_line_closes_it(
        self,
    ):
        bill = self._bill(100)
        part, whole = self._import_lines(
            (-40, bill.name, None, "15"), (-100, bill.name, None, "16")
        )
        self.assertTrue(whole.is_reconciled)
        self.assertFalse(part.is_reconciled)
        self.assertFalse(self._suggested(part, bill))

    def test_a_suggestion_of_a_bill_that_a_later_import_closed_is_computed_again(self):
        # each statement is created by its own call, so the suggestion that the first
        # one saved is not touched by the second
        bill = self._bill(100)
        part = self._import(-40, bill.name)
        self.assertTrue(self._suggested(part, bill))
        whole = self._import(-100, bill.name)
        self.assertTrue(whole.is_reconciled)
        self.env.invalidate_all()
        self.assertFalse(self._suggested(part, bill))
        self.assertFalse(part.can_reconcile)

    def test_a_suggestion_of_a_bill_that_went_back_to_draft_is_computed_again(self):
        bill = self._bill(100)
        part = self._import(-40, bill.name)
        bill.button_draft()
        self.env.invalidate_all()
        self.assertFalse(self._suggested(part, bill))
        self.assertFalse(part.can_reconcile)

    def test_a_line_whose_bill_was_closed_suggests_the_open_one_that_fits_now(self):
        first = self._bill(100)
        first.payment_reference = "ORDER-77"
        part = self._import(-40, "ORDER-77")
        self.assertTrue(self._suggested(part, first))
        second = self._bill(100)
        second.payment_reference = "ORDER-77"
        self._import(-100, first.name)
        self.assertEqual(first.payment_state, "paid")
        self.env.invalidate_all()
        self.assertTrue(self._suggested(part, second))

    def test_a_piece_of_the_number_with_the_whole_sum_is_a_suggestion_only(self):
        bill = self._bill(100)
        bill.payment_reference = "ORDER-7781"
        line = self._import(-100, "7781")
        self.assertFalse(line.is_reconciled)
        self.assertEqual(bill.payment_state, "not_paid")
        self.assertTrue(self._suggested(line, bill))

    def test_a_text_that_says_nothing_names_no_document(self):
        # every open document contains an empty text, and a wildcard of the database
        # stands for any text; one document is open at a time, as a text that fits
        # several of them suggests none
        for text in ("", "   ", "%", "_"):
            with self.subTest(text=text):
                bill = self._bill(100)
                line = self._import(-100, text, partner=bill.partner_id)
                self.assertFalse(line.is_reconciled)
                self.assertEqual(bill.payment_state, "not_paid")
                self.assertFalse(self._suggested(line, bill))
                bill.button_draft()
                bill.button_cancel()

    def test_the_whole_number_closes_the_line_in_any_case_and_with_spaces_around(self):
        for field in ("name", "payment_reference", "ref"):
            with self.subTest(field=field):
                bill = self._bill(100)
                if field != "name":
                    bill[field] = f"Order-{field}-A"
                line = self._import(-100, f"  {bill[field].upper()} ")
                self.assertTrue(line.is_reconciled)
                self.assertEqual(bill.payment_state, "paid")

    def _shown_bill_closed_by_another_import(self, reference):
        """A line whose saved suggestion is a bill that is paid by now, and another
        open bill with the same reference."""
        first = self._bill(100)
        first.payment_reference = reference
        part = self._import(-40, reference)
        self.assertTrue(self._suggested(part, first))
        second = self._bill(100)
        second.payment_reference = reference
        self._import(-100, first.name)
        self.assertEqual(first.payment_state, "paid")
        self.env.invalidate_all()
        return part, second

    def test_the_button_does_not_pay_a_bill_that_was_not_shown(self):
        for button in ("reconcile_bank_line", "action_to_check"):
            with self.subTest(button=button):
                part, second = self._shown_bill_closed_by_another_import(
                    f"ORDER-{button}"
                )
                answer = getattr(part, button)()
                self.assertFalse(part.is_reconciled)
                self.assertEqual(second.amount_residual, 100)
                self.assertTrue(answer["params"]["message"])
                # the new suggestion is saved, so the next press accepts it
                self.env.invalidate_all()
                self.assertTrue(self._suggested(part, second))
                part.reconcile_bank_line()
                self.assertTrue(part.is_reconciled)
                self.assertEqual(second.amount_residual, 60)

    def test_the_button_says_that_the_bill_was_closed_when_no_other_fits(self):
        bill = self._bill(100)
        part = self._import(-40, bill.name)
        self._import(-100, bill.name)
        self.env.invalidate_all()
        answer = part.reconcile_bank_line()
        self.assertTrue(answer["params"]["message"])
        self.assertFalse(part.is_reconciled)

    def test_the_open_bill_picked_beside_a_closed_one_stays(self):
        closed, still_open = self._bill(100), self._bill(50)
        line = self._import(-150, "by hand", partner=closed.partner_id)
        for bill in (closed, still_open):
            line._add_account_move_line(
                bill.line_ids.filtered(
                    lambda row: row.account_id.account_type == "liability_payable"
                )
            )
        self._import(-100, closed.name)
        self.env.invalidate_all()
        self.assertFalse(self._suggested(line, closed))
        self.assertTrue(self._suggested(line, still_open))
        self.assertAlmostEqual(
            sum(entry["amount"] for entry in line.reconcile_data_info["data"]), 0
        )

    def test_a_text_of_other_white_space_closes_no_document(self):
        for text, reference in (("\t", " \t "), ("\xa0", "\xa0")):
            with self.subTest(text=text):
                bill = self._bill(100)
                bill.payment_reference = reference
                line = self._import(-100, text)
                self.assertFalse(line.is_reconciled)
                self.assertEqual(bill.payment_state, "not_paid")
