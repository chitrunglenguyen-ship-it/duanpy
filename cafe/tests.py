from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    CafeTable,
    Category,
    Expense,
    Ingredient,
    LoyaltyTransaction,
    Order,
    OrderItem,
    OrderPayment,
    Product,
    ProductRecipe,
    Promotion,
    Reservation,
    ShiftSlot,
    StaffShift,
    StockMovement,
    TableChangeRequest,
    UserProfile,
    ensure_user_profile,
)
from .services import resolve_table_change


class CafeFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="guest", password="test-password")
        self.category = Category.objects.create(name="Coffee")
        self.product = Product.objects.create(
            category=self.category,
            name="Latte",
            price=39000,
        )
        self.table = CafeTable.objects.create(number="T1")
        self.client.login(username="guest", password="test-password")

    def test_add_and_checkout_creates_order_and_occupies_table(self):
        self.client.post(reverse("cart_add", args=[self.product.id]))

        response = self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "customer_name": "Nguyen Van A",
        })

        self.assertRedirects(response, reverse("customer_home"))
        order = Order.objects.get()
        self.assertEqual(order.customer_name, "Nguyen Van A")
        self.assertEqual(order.customer, self.user)
        self.assertEqual(order.items.get().product, self.product)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "occupied")

    def test_invalid_cart_quantity_is_not_stored(self):
        session = self.client.session
        session["cart"] = {str(self.product.id): "invalid"}
        session.save()

        response = self.client.get(reverse("customer_home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Giỏ hàng đang trống.")

    def test_customer_cannot_access_dashboard(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("customer_home"))

    def test_staff_can_access_dashboard(self):
        self.user.profile.role = "staff"
        self.user.profile.save()

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)

    def test_existing_user_without_profile_is_backfilled(self):
        self.user.profile.delete()

        profile = ensure_user_profile(self.user)

        self.assertEqual(profile.role, UserProfile.Roles.CUSTOMER)
        self.assertEqual(self.user.profile.role, UserProfile.Roles.CUSTOMER)

    def test_staff_can_open_reports(self):
        self.user.profile.role = "staff"
        self.user.profile.save()

        response = self.client.get(reverse("reports"))

        self.assertEqual(response.status_code, 200)

    def test_customer_can_open_order_history(self):
        response = self.client.get(reverse("customer_orders"))

        self.assertEqual(response.status_code, 200)

    def test_customer_can_request_table_change_and_staff_can_approve(self):
        order = Order.objects.create(
            table=self.table,
            customer=self.user,
            customer_name="Guest",
            status="served",
        )
        new_table = CafeTable.objects.create(number="T2")
        self.table.status = "occupied"
        self.table.save(update_fields=["status"])

        response = self.client.post(
            reverse("request_table_change", args=[order.id]),
            {"table_id": new_table.id},
        )

        self.assertRedirects(response, reverse("customer_orders"))
        change_request = TableChangeRequest.objects.get(order=order)
        self.assertEqual(change_request.status, TableChangeRequest.Statuses.PENDING)
        self.assertEqual(order.table_id, self.table.id)
        order_page = self.client.get(reverse("customer_orders"))
        self.assertContains(order_page, "Yêu cầu bàn T2")
        self.assertNotContains(order_page, "Gửi yêu cầu đổi bàn")

        self.user.profile.role = "staff"
        self.user.profile.save()
        resolve_table_change(change_request.id, self.user, approve=True)

        order.refresh_from_db()
        self.table.refresh_from_db()
        new_table.refresh_from_db()
        change_request.refresh_from_db()
        self.assertEqual(order.table_id, new_table.id)
        self.assertEqual(self.table.status, "available")
        self.assertEqual(new_table.status, "occupied")
        self.assertEqual(change_request.status, TableChangeRequest.Statuses.APPROVED)

    def test_customer_cannot_request_table_change_for_another_customer(self):
        other_customer = User.objects.create_user(
            username="other",
            password="Strong-test-password-123",
        )
        order = Order.objects.create(
            table=self.table,
            customer=other_customer,
            customer_name="Other",
        )
        new_table = CafeTable.objects.create(number="T2")

        response = self.client.post(
            reverse("request_table_change", args=[order.id]),
            {"table_id": new_table.id},
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(TableChangeRequest.objects.exists())

    def test_admin_can_create_staff_account(self):
        admin_user = User.objects.create_superuser(
            username="admin",
            password="admin-password",
            email="admin@example.com",
        )
        Group.objects.get_or_create(name="Nhân viên")
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("admin:cafe_create_staff"),
            {
                "username": "employee01",
                "first_name": "Nhan",
                "last_name": "Vien",
                "phone": "0900000000",
                "password1": "Strong-test-password-123",
                "password2": "Strong-test-password-123",
            },
        )

        self.assertRedirects(response, reverse("admin:auth_user_changelist"))
        staff = User.objects.get(username="employee01")
        self.assertEqual(staff.profile.role, "staff")
        self.assertEqual(staff.profile.phone, "0900000000")

    def test_staff_can_register_and_cancel_a_shift(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate() + timedelta(days=1),
            start_time=time(8, 0),
            end_time=time(12, 0),
            capacity=2,
        )

        page = self.client.get(reverse("shift_signup"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Đăng ký ca")

        response = self.client.post(reverse("shift_signup"), {
            "shift_id": shift.id,
            "action": "register",
        })
        self.assertRedirects(response, reverse("shift_signup"))
        self.assertTrue(StaffShift.objects.filter(user=self.user, shift=shift).exists())

        self.client.post(reverse("shift_signup"), {
            "shift_id": shift.id,
            "action": "cancel",
        })
        self.assertFalse(StaffShift.objects.filter(user=self.user, shift=shift).exists())

    def test_staff_cannot_register_for_overlapping_shift(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate() + timedelta(days=1),
            start_time=time(8, 0),
            end_time=time(12, 0),
        )
        overlapping_shift = ShiftSlot.objects.create(
            date=shift.date,
            start_time=time(11, 0),
            end_time=time(15, 0),
        )
        StaffShift.objects.create(user=self.user, shift=shift)

        self.client.post(reverse("shift_signup"), {
            "shift_id": overlapping_shift.id,
            "action": "register",
        })

        self.assertFalse(
            StaffShift.objects.filter(user=self.user, shift=overlapping_shift).exists()
        )

    def test_customer_cannot_register_for_shifts(self):
        response = self.client.get(reverse("shift_signup"))

        self.assertRedirects(response, reverse("customer_home"))

    def test_shift_capacity_is_enforced(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate() + timedelta(days=1),
            start_time=time(8, 0),
            end_time=time(12, 0),
            capacity=1,
        )
        other_staff = User.objects.create_user(username="staff2", password="strong-password")
        other_staff.profile.role = "staff"
        other_staff.profile.save()
        StaffShift.objects.create(user=other_staff, shift=shift)

        self.client.post(reverse("shift_signup"), {
            "shift_id": shift.id,
            "action": "register",
        })

        self.assertFalse(
            StaffShift.objects.filter(user=self.user, shift=shift).exists()
        )

    def test_paid_order_consumes_recipe_and_awards_points_once(self):
        ingredient = Ingredient.objects.create(
            name="Hạt cà phê",
            unit="g",
            stock=Decimal("100"),
            reorder_level=Decimal("20"),
            average_cost=Decimal("5"),
        )
        ProductRecipe.objects.create(
            product=self.product,
            ingredient=ingredient,
            quantity=Decimal("10"),
        )
        self.user.profile.role = "staff"
        self.user.profile.loyalty_points = 50
        self.user.profile.save()
        self.client.post(reverse("cart_add", args=[self.product.id]))
        self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "redeem_points": "5",
        })
        order = Order.objects.get()
        self.assertEqual(order.discount_amount, Decimal("500"))
        self.assertEqual(order.total, Decimal("38500"))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.loyalty_points, 45)

        response = self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})
        self.assertRedirects(response, reverse("dashboard"))
        ingredient.refresh_from_db()
        self.user.profile.refresh_from_db()
        self.assertEqual(ingredient.stock, Decimal("90"))
        self.assertEqual(self.user.profile.loyalty_points, 48)
        self.assertEqual(StockMovement.objects.filter(order=order, source="sale").count(), 1)

        self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})
        self.assertEqual(StockMovement.objects.filter(order=order, source="sale").count(), 1)
        self.assertEqual(
            LoyaltyTransaction.objects.filter(
                order=order,
                transaction_type=LoyaltyTransaction.Types.EARN,
            ).count(),
            1,
        )

    def test_insufficient_ingredients_prevent_payment(self):
        ingredient = Ingredient.objects.create(name="Sữa", unit="ml", stock=0)
        ProductRecipe.objects.create(product=self.product, ingredient=ingredient, quantity=100)
        self.user.profile.role = "staff"
        self.user.profile.save()
        self.client.post(reverse("cart_add", args=[self.product.id]))
        self.client.post(reverse("checkout"), {"table": self.table.id})
        order = Order.objects.get()

        self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})

        order.refresh_from_db()
        self.assertEqual(order.status, "new")
        self.assertFalse(order.inventory_consumed)
        self.assertFalse(StockMovement.objects.filter(order=order).exists())

    def test_customer_reservation_rejects_overlapping_booking(self):
        starts_at = timezone.localtime() + timedelta(days=1)
        starts_at = starts_at.replace(hour=10, minute=0, second=0, microsecond=0)
        ends_at = starts_at + timedelta(hours=2)
        payload = {
            "table_id": self.table.id,
            "reserved_at": starts_at.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": ends_at.strftime("%Y-%m-%dT%H:%M"),
            "guest_count": 2,
            "customer_name": "Guest",
            "phone": "0900000000",
        }

        self.client.post(reverse("create_reservation"), payload)
        self.client.post(reverse("create_reservation"), payload)

        self.assertEqual(Reservation.objects.count(), 1)

    def test_manager_can_record_expenses_and_view_profit(self):
        self.user.profile.role = "manager"
        self.user.profile.save()
        self.client.post(reverse("expenses"), {
            "category": "Điện nước",
            "amount": "10000",
            "spent_at": timezone.localdate().isoformat(),
            "note": "",
        })
        ingredient = Ingredient.objects.create(name="Trà", unit="g", stock=100, average_cost=Decimal("2"))
        ProductRecipe.objects.create(product=self.product, ingredient=ingredient, quantity=10)
        self.user.profile.role = "staff"
        self.user.profile.save()
        self.client.post(reverse("cart_add", args=[self.product.id]))
        self.client.post(reverse("checkout"), {"table": self.table.id})
        order = Order.objects.get()
        self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})
        self.user.profile.role = "manager"
        self.user.profile.save()

        response = self.client.get(reverse("reports"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["period_expenses"], Decimal("10000"))
        self.assertEqual(response.context["period_cost_of_goods"], Decimal("20"))
        self.assertEqual(response.context["period_profit"], Decimal("28980"))
        self.assertEqual(Expense.objects.count(), 1)

    def test_staff_can_check_in_and_out_of_registered_shift(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate(),
            start_time=time(0, 0),
            end_time=time(23, 59),
        )
        registration = StaffShift.objects.create(user=self.user, shift=shift)

        self.client.post(reverse("attendance"), {
            "registration_id": registration.id,
            "action": "check_in",
        })
        registration.refresh_from_db()
        self.assertIsNotNone(registration.checked_in_at)
        self.client.post(reverse("attendance"), {
            "registration_id": registration.id,
            "action": "check_out",
        })
        registration.refresh_from_db()
        self.assertIsNotNone(registration.checked_out_at)
        self.assertGreaterEqual(registration.checked_out_at, registration.checked_in_at)

    def test_cancelled_order_refunds_redeemed_points(self):
        self.user.profile.loyalty_points = 10
        self.user.profile.save()
        self.client.post(reverse("cart_add", args=[self.product.id]))
        self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "redeem_points": "5",
        })
        order = Order.objects.get()
        self.user.profile.refresh_from_db()
        self.user.profile.role = "staff"
        self.user.profile.save()

        self.client.post(reverse("update_order", args=[order.id]), {"status": "cancelled"})

        self.user.profile.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(self.user.profile.loyalty_points, 10)
        self.assertTrue(
            LoyaltyTransaction.objects.filter(
                order=order,
                transaction_type=LoyaltyTransaction.Types.REFUND,
                points=5,
            ).exists()
        )

    def test_new_management_pages_render_for_authorized_roles(self):
        self.user.profile.role = "manager"
        self.user.profile.save()
        for route_name in ("inventory", "expenses", "manage_reservations", "reports", "dashboard"):
            with self.subTest(route=route_name):
                self.assertEqual(self.client.get(reverse(route_name)).status_code, 200)

        self.user.profile.role = "staff"
        self.user.profile.save()
        self.assertEqual(self.client.get(reverse("attendance")).status_code, 200)

    def test_customer_cannot_access_financial_management_pages(self):
        for route_name in ("inventory", "expenses"):
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))
                self.assertRedirects(response, reverse("customer_home"))

    def test_admin_can_open_attendance_from_admin_index(self):
        admin_user = User.objects.create_user(
            username="staff_admin",
            password="Strong-test-password-123",
            is_staff=True,
        )
        self.client.force_login(admin_user)

        index_response = self.client.get(reverse("admin:index"))
        attendance_response = self.client.get(reverse("attendance"))

        self.assertEqual(index_response.status_code, 200)
        self.assertContains(index_response, reverse("attendance"))
        self.assertEqual(attendance_response.status_code, 200)

    def test_admin_cannot_manually_add_table_change_request(self):
        admin_user = User.objects.create_superuser(
            username="table_admin",
            password="Strong-test-password-123",
            email="table-admin@example.com",
        )
        self.client.force_login(admin_user)

        list_response = self.client.get(reverse("admin:cafe_tablechangerequest_changelist"))
        add_response = self.client.get(reverse("admin:cafe_tablechangerequest_add"))

        self.assertEqual(list_response.status_code, 200)
        self.assertNotContains(list_response, "Thêm Yêu cầu đổi bàn")
        self.assertEqual(add_response.status_code, 403)

    def test_voucher_and_loyalty_points_reduce_checkout_total(self):
        self.user.profile.loyalty_points = 100
        self.user.profile.save()
        promotion = Promotion.objects.create(
            code="welcome10",
            discount_type=Promotion.DiscountTypes.PERCENT,
            discount_value=10,
            usage_limit=1,
        )
        self.client.post(reverse("cart_add", args=[self.product.id]))

        self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "promotion_code": " welcome10 ",
            "redeem_points": "100",
        })

        order = Order.objects.get()
        self.assertEqual(order.promotion, promotion)
        self.assertEqual(order.promotion_discount_amount, Decimal("3900"))
        self.assertEqual(order.discount_amount, Decimal("10000"))
        self.assertEqual(order.total, Decimal("25100"))

        self.user.profile.role = "staff"
        self.user.profile.save()
        self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})
        promotion.refresh_from_db()
        self.assertEqual(promotion.used_count, 1)

    def test_voucher_minimum_order_is_enforced(self):
        Promotion.objects.create(
            code="MIN50",
            discount_type=Promotion.DiscountTypes.FIXED,
            discount_value=5000,
            minimum_order=50000,
        )
        self.client.post(reverse("cart_add", args=[self.product.id]))

        self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "promotion_code": "MIN50",
        })

        self.assertFalse(Order.objects.exists())

    def test_split_payments_settle_order_after_remaining_amount_is_paid(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        order = Order.objects.create(
            table=self.table,
            customer=self.user,
            customer_name="Guest",
            status="served",
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=self.product.price,
        )

        self.client.post(reverse("split_payment", args=[order.id]), {
            "amount": "15000",
            "method": OrderPayment.Methods.TRANSFER,
        })
        order.refresh_from_db()
        self.assertEqual(order.status, "served")
        self.assertEqual(order.paid_amount, Decimal("15000"))
        self.assertEqual(order.outstanding_amount, Decimal("24000"))

        self.client.post(reverse("split_payment", args=[order.id]), {
            "amount": "24000",
            "method": OrderPayment.Methods.CASH,
        })
        order.refresh_from_db()
        self.assertEqual(order.status, "paid")
        self.assertEqual(order.payments.filter(
            payment_type=OrderPayment.Types.PAYMENT
        ).count(), 2)
        self.assertEqual(order.customer.profile.loyalty_points, 3)

    def test_staff_invoice_shows_supplied_vietqr_and_requires_confirmation(self):
        self.user.profile.role = "staff"
        self.user.profile.save()
        self.table.status = "occupied"
        self.table.save(update_fields=["status"])
        order = Order.objects.create(
            table=self.table,
            customer=self.user,
            customer_name="Guest",
            status="served",
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=self.product.price,
        )

        page = self.client.get(
            reverse("checkout_table"),
            {"table_id": self.table.id},
        )

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Hóa đơn bàn T1")
        self.assertContains(page, "payment-qr.png")
        self.assertContains(page, "LE NGUYEN CHI TRUNG")
        self.assertContains(page, "0859570272")
        self.assertContains(page, "39.000 đ")
        self.assertContains(page, f"HD{self.table.id}")

        response = self.client.post(reverse("checkout_table"), {
            "table_id": self.table.id,
            "method": OrderPayment.Methods.TRANSFER,
        })
        self.assertRedirects(
            response,
            f"{reverse('checkout_table')}?table_id={self.table.id}",
        )
        self.assertFalse(order.payments.exists())

        response = self.client.post(reverse("checkout_table"), {
            "table_id": self.table.id,
            "method": OrderPayment.Methods.TRANSFER,
            "transfer_verified": "on",
        })
        self.assertRedirects(response, reverse("dashboard"))
        order.refresh_from_db()
        self.table.refresh_from_db()
        payment = order.payments.get()
        self.assertEqual(payment.method, OrderPayment.Methods.TRANSFER)
        self.assertEqual(payment.amount, Decimal("39000"))
        self.assertEqual(order.status, "paid")
        self.assertEqual(self.table.status, "available")

    def test_refunding_paid_order_returns_stock_and_loyalty_points(self):
        ingredient = Ingredient.objects.create(
            name="Hạt hoàn đơn",
            unit="g",
            stock=100,
            average_cost=Decimal("5"),
        )
        ProductRecipe.objects.create(
            product=self.product,
            ingredient=ingredient,
            quantity=10,
        )
        self.user.profile.role = "staff"
        self.user.profile.loyalty_points = 20
        self.user.profile.save()
        self.client.post(reverse("cart_add", args=[self.product.id]))
        self.client.post(reverse("checkout"), {
            "table": self.table.id,
            "redeem_points": "5",
        })
        order = Order.objects.get()
        self.client.post(reverse("update_order", args=[order.id]), {"status": "paid"})

        self.client.post(reverse("update_order", args=[order.id]), {"status": "cancelled"})

        order.refresh_from_db()
        ingredient.refresh_from_db()
        self.user.profile.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(ingredient.stock, Decimal("100"))
        self.assertEqual(self.user.profile.loyalty_points, 20)
        self.assertEqual(StockMovement.objects.filter(
            order=order,
            source=StockMovement.Sources.RETURN,
        ).count(), 1)
        self.assertTrue(order.payments.filter(
            payment_type=OrderPayment.Types.REFUND,
            amount=order.total,
        ).exists())

    def test_attendance_calculates_monthly_wages_from_actual_hours(self):
        self.user.profile.role = "manager"
        self.user.profile.hourly_wage = Decimal("50000")
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate(),
            start_time=time(8, 0),
            end_time=time(12, 0),
        )
        StaffShift.objects.create(
            user=self.user,
            shift=shift,
            checked_in_at=timezone.now() - timedelta(hours=4),
            checked_out_at=timezone.now(),
        )

        response = self.client.get(reverse("attendance"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["monthly_wage_total"], Decimal("200000"))

    def test_profit_report_deducts_attendance_wages(self):
        self.user.profile.role = "manager"
        self.user.profile.hourly_wage = Decimal("5000")
        self.user.profile.save()
        shift = ShiftSlot.objects.create(
            date=timezone.localdate(),
            start_time=time(8, 0),
            end_time=time(12, 0),
        )
        StaffShift.objects.create(
            user=self.user,
            shift=shift,
            checked_in_at=timezone.now() - timedelta(hours=1),
            checked_out_at=timezone.now(),
        )
        order = Order.objects.create(
            table=self.table,
            customer=self.user,
            customer_name="Guest",
            status="paid",
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=self.product.price,
        )

        response = self.client.get(reverse("reports"))

        self.assertEqual(response.context["period_payroll"], Decimal("5000"))
        self.assertEqual(response.context["period_profit"], Decimal("34000"))

    def test_inventory_page_lists_low_stock_ingredients(self):
        self.user.profile.role = "manager"
        self.user.profile.save()
        low_stock = Ingredient.objects.create(
            name="Thiếu sữa",
            unit="ml",
            stock=2,
            reorder_level=5,
        )
        Ingredient.objects.create(
            name="Đủ trà",
            unit="g",
            stock=20,
            reorder_level=5,
        )

        response = self.client.get(reverse("inventory"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["low_stock_ingredients"]), [low_stock])
