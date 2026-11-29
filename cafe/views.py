from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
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
    Promotion,
    Reservation,
    ShiftSlot,
    StaffShift,
    StockMovement,
    TableChangeRequest,
    UserProfile,
    ensure_user_profile,
)
from .services import (
    LOYALTY_POINT_VALUE,
    adjust_inventory,
    cancel_order,
    mark_order_paid,
    record_order_payment,
    resolve_table_change,
)
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

def can_manage_store(user):
    if user.is_superuser:
        return True
    try:
        role = ensure_user_profile(user).role
    except UserProfile.DoesNotExist:
        return False
    return role in ("staff", "manager")


def can_register_shifts(user):
    if user.is_staff:
        return True
    try:
        role = ensure_user_profile(user).role
    except UserProfile.DoesNotExist:
        return False
    return role in (UserProfile.Roles.STAFF, UserProfile.Roles.MANAGER)


def can_manage_finances(user):
    if user.is_superuser:
        return True
    try:
        return ensure_user_profile(user).role == UserProfile.Roles.MANAGER
    except UserProfile.DoesNotExist:
        return False


def can_manage_attendance(user):
    return user.is_staff or can_manage_finances(user)


def _shift_wage(registration):
    if not registration.checked_in_at or not registration.checked_out_at:
        return Decimal("0")
    worked_seconds = max(
        0,
        (registration.checked_out_at - registration.checked_in_at).total_seconds(),
    )
    worked_hours = Decimal(str(worked_seconds)) / Decimal("3600")
    return (worked_hours * ensure_user_profile(registration.user).hourly_wage).quantize(
        Decimal("1"),
        rounding=ROUND_HALF_UP,
    )


def _revenue_for_period(start, end):
    payments = OrderPayment.objects.filter(
        created_at__date__gte=start,
        created_at__date__lte=end,
    )
    received = payments.filter(
        payment_type=OrderPayment.Types.PAYMENT
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    refunded = payments.filter(
        payment_type=OrderPayment.Types.REFUND
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    legacy_paid_orders = Order.objects.filter(
        status="paid",
        created_at__date__gte=start,
        created_at__date__lte=end,
    ).exclude(
        payments__payment_type=OrderPayment.Types.PAYMENT
    ).distinct()
    legacy_revenue = sum(
        (order.total for order in legacy_paid_orders),
        Decimal("0"),
    )
    return received - refunded + legacy_revenue


@login_required
def dashboard(request):
    if not can_manage_store(request.user):
        return redirect("customer_home")
    today = timezone.localdate()
    active_orders = Order.objects.exclude(status__in=("paid", "cancelled"))
    today_orders = Order.objects.filter(created_at__date=today)
    today_cost = StockMovement.objects.filter(
        created_at__date=today,
        source=StockMovement.Sources.SALE,
        direction=StockMovement.Directions.OUT,
    ).aggregate(total=Sum(F("quantity") * F("unit_cost")))["total"] or Decimal("0")
    today_returns = StockMovement.objects.filter(
        created_at__date=today,
        source=StockMovement.Sources.RETURN,
        direction=StockMovement.Directions.IN,
    ).aggregate(total=Sum(F("quantity") * F("unit_cost")))["total"] or Decimal("0")
    today_expenses = Expense.objects.filter(spent_at=today).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0")
    today_payroll = sum(
        (
            _shift_wage(registration)
            for registration in StaffShift.objects.filter(
                shift__date=today,
                checked_in_at__isnull=False,
                checked_out_at__isnull=False,
            ).select_related("user__profile")
        ),
        Decimal("0"),
    )
    today_revenue = _revenue_for_period(today, today)
    revenue_by_day = []
    for day in reversed(range(7)):
        current_day = today - timedelta(days=day)
        day_revenue = _revenue_for_period(current_day, current_day)
        revenue_by_day.append({"day": current_day, "revenue": day_revenue})
    low_stock_ingredients = Ingredient.objects.filter(
        stock__lte=F("reorder_level")
    ).order_by("stock", "name")
    context = {
        "tables": CafeTable.objects.all(),
        "active_table_count": CafeTable.objects.exclude(status="available").count(),
        "active_order_count": active_orders.count(),
        "today_order_count": today_orders.count(),
        "today_revenue": today_revenue,
        "today_profit": today_revenue - today_cost + today_returns - today_expenses - today_payroll,
        "today_expenses": today_expenses,
        "today_payroll": today_payroll,
        "today_cost_of_goods": today_cost - today_returns,
        "revenue_by_day": revenue_by_day,
        "products": Product.objects.filter(available=True).select_related("category")[:8],
        "orders": active_orders.select_related("table").prefetch_related("payments")[:10],
        "categories": Category.objects.annotate(product_count=Count("products")).all(),
        "low_stock_count": low_stock_ingredients.count(),
        "low_stock_ingredients": low_stock_ingredients[:8],
        "today_reservation_count": Reservation.objects.filter(
            reserved_at__date=today,
            status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
        ).count(),
        "today_staff_count": StaffShift.objects.filter(shift__date=today).count(),
    }
    return render(request, "cafe/dashboard.html", context)


@login_required
def shift_signup(request):
    if not can_register_shifts(request.user):
        return redirect("customer_home")

    now = timezone.localtime()
    upcoming_shifts = Q(date__gt=now.date()) | Q(
        date=now.date(),
        start_time__gt=now.time(),
    )
    if request.method == "POST":
        with transaction.atomic():
            shift = ShiftSlot.objects.select_for_update().filter(
                id=request.POST.get("shift_id"),
            ).filter(upcoming_shifts).first()
            if shift is None:
                messages.error(request, "Ca làm việc không tồn tại hoặc đã bắt đầu.")
                return redirect("shift_signup")
            if request.POST.get("action") == "cancel":
                deleted, _ = StaffShift.objects.filter(user=request.user, shift=shift).delete()
                if deleted:
                    messages.success(request, "Đã hủy đăng ký ca.")
                else:
                    messages.info(request, "Bạn chưa đăng ký ca này.")
            elif request.POST.get("action") == "register":
                if StaffShift.objects.filter(user=request.user, shift=shift).exists():
                    messages.info(request, "Bạn đã đăng ký ca này rồi.")
                elif StaffShift.objects.filter(
                    user=request.user,
                    shift__date=shift.date,
                    shift__start_time__lt=shift.end_time,
                    shift__end_time__gt=shift.start_time,
                ).exists():
                    messages.error(request, "Ca này bị trùng với ca bạn đã đăng ký.")
                elif shift.registrations.count() >= shift.capacity:
                    messages.error(request, "Ca này đã đủ nhân viên.")
                else:
                    StaffShift.objects.create(user=request.user, shift=shift)
                    messages.success(request, "Đăng ký ca thành công.")
            else:
                messages.error(request, "Thao tác đăng ký ca không hợp lệ.")
        return redirect("shift_signup")

    shifts = ShiftSlot.objects.filter(upcoming_shifts).annotate(
        signup_count=Count("registrations"),
    )
    registered_shift_ids = StaffShift.objects.filter(
        user=request.user,
    ).filter(
        Q(shift__date__gt=now.date())
        | Q(shift__date=now.date(), shift__start_time__gt=now.time())
    ).values_list("shift_id", flat=True)
    return render(request, "cafe/shift_signup.html", {
        "shifts": shifts,
        "registered_shift_ids": registered_shift_ids,
    })


@login_required
def update_order(request, order_id):
    if request.method != "POST":
        return redirect("dashboard")
    if not can_manage_store(request.user):
        return redirect("customer_home")
    order = get_object_or_404(Order, id=order_id)
    status = request.POST.get("status")
    valid_statuses = dict(Order.STATUSES)
    if status not in valid_statuses:
        messages.error(request, "Trạng thái đơn hàng không hợp lệ.")
        return redirect("dashboard")
    if order.status == "cancelled" and status != order.status:
        messages.error(request, "Đơn đã hủy không thể đổi trạng thái.")
        return redirect("dashboard")
    if order.status == "paid" and status not in ("paid", "cancelled"):
        messages.error(request, "Đơn đã thanh toán chỉ có thể được hoàn tiền.")
        return redirect("dashboard")
    try:
        if status == "paid":
            order = mark_order_paid(order.id, request.user)
        elif status == "cancelled":
            order = cancel_order(order.id, request.user)
        else:
            order.status = status
            order.save(update_fields=["status"])
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("dashboard")
    if status in ("paid", "cancelled"):
        if not order.table.orders.exclude(id=order.id).exclude(status__in=("paid", "cancelled")).exists():
            order.table.status = "available"
            order.table.save(update_fields=["status"])
    messages.success(request, f"Đã cập nhật đơn #{order.id}: {valid_statuses[status]}.")
    return redirect("dashboard")


@login_required
def split_payment(request, order_id):
    if request.method != "POST" or not can_manage_store(request.user):
        return redirect("customer_home")
    try:
        order = record_order_payment(
            order_id=order_id,
            amount=request.POST.get("amount", ""),
            method=request.POST.get("method", OrderPayment.Methods.CASH),
            actor=request.user,
        )
    except (ValidationError, Order.DoesNotExist) as error:
        messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else str(error))
        return redirect("dashboard")
    if order.status == "paid":
        if not order.table.orders.exclude(id=order.id).exclude(status__in=("paid", "cancelled")).exists():
            order.table.status = "available"
            order.table.save(update_fields=["status"])
        messages.success(request, f"Đã thanh toán đủ đơn #{order.id}.")
    else:
        messages.success(
            request,
            f"Đã ghi nhận một phần thanh toán đơn #{order.id}; còn phải thu {order.outstanding_amount:,.0f} đ.",
        )
    return redirect("dashboard")


@login_required
def checkout_table(request):
    if not can_manage_store(request.user):
        return redirect("customer_home")

    table_id = request.POST.get("table_id") if request.method == "POST" else request.GET.get("table_id")
    if not table_id:
        return redirect("dashboard")
    table = get_object_or_404(CafeTable, id=table_id)
    if request.method == "POST":
        method = request.POST.get("method", OrderPayment.Methods.CASH)
        if method not in OrderPayment.Methods.values:
            messages.error(request, "Phương thức thanh toán không hợp lệ.")
            return redirect(f"{request.path}?table_id={table.id}")
        if method == OrderPayment.Methods.TRANSFER:
            if request.POST.get("transfer_verified") != "on":
                messages.error(request, "Vui lòng xác nhận đã kiểm tra giao dịch chuyển khoản.")
                return redirect(f"{request.path}?table_id={table.id}")

        try:
            with transaction.atomic():
                locked_table = CafeTable.objects.select_for_update().get(pk=table.id)
                active_orders = list(
                    locked_table.orders.select_for_update()
                    .exclude(status__in=("paid", "cancelled"))
                    .order_by("pk")
                )
                if not active_orders:
                    messages.info(request, f"Bàn {locked_table.number} không còn hóa đơn cần thanh toán.")
                    return redirect("dashboard")
                for order in active_orders:
                    if order.outstanding_amount > 0:
                        record_order_payment(
                            order_id=order.id,
                            amount=order.outstanding_amount,
                            method=method,
                            actor=request.user,
                        )
                    else:
                        mark_order_paid(order.id, request.user)
                locked_table.status = "available"
                locked_table.save(update_fields=["status"])
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect(f"{request.path}?table_id={table.id}")
        messages.success(request, f"Đã thanh toán hóa đơn và trả bàn {table.number}.")
        return redirect("dashboard")

    active_orders = list(
        table.orders.exclude(status__in=("paid", "cancelled"))
        .prefetch_related("items__product")
        .order_by("pk")
    )
    if not active_orders:
        messages.info(request, f"Bàn {table.number} không có hóa đơn cần thanh toán.")
        return redirect("dashboard")

    outstanding_total = sum(
        (order.outstanding_amount for order in active_orders),
        Decimal("0"),
    )
    return render(request, "cafe/checkout.html", {
        "table": table,
        "orders": active_orders,
        "outstanding_total": outstanding_total,
        "qr_available": outstanding_total > 0,
        "transfer_method": OrderPayment.Methods.TRANSFER,
    })


@login_required
def role_home(request):
    if not can_manage_store(request.user):
        return redirect("customer_home")
    return redirect("dashboard")


def _get_cart(request):
    return request.session.get("cart", {})


def _safe_quantity(value, default=0):
    try:
        return max(0, min(int(value), 99))
    except (TypeError, ValueError):
        return default


def _cart_details(request):
    cart = _get_cart(request)
    product_ids = [
        product_id
        for product_id in cart
        if str(product_id).isdigit()
    ]
    products = Product.objects.filter(id__in=product_ids, available=True)
    items = []
    total = Decimal("0")
    for product in products:
        quantity = _safe_quantity(cart.get(str(product.id), cart.get(product.id, 0)), 0)
        if quantity == 0:
            continue
        subtotal = product.price * quantity
        items.append({"product": product, "quantity": quantity, "subtotal": subtotal})
        total += subtotal
    return items, total


@login_required
def customer_home(request):
    products = Product.objects.filter(available=True).select_related("category")
    cart_items, cart_total = _cart_details(request)
    profile = ensure_user_profile(request.user)
    return render(request, "cafe/customer.html", {
        "products": products,
        "cart_items": cart_items,
        "cart_total": cart_total,
        "tables": CafeTable.objects.all(),
        "cart_count": sum(item["quantity"] for item in cart_items),
        "loyalty_points": profile.loyalty_points,
        "reservation_minimum": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
        "max_redeemable_points": min(
            profile.loyalty_points,
            int(cart_total // LOYALTY_POINT_VALUE),
        ),
        "reservations": Reservation.objects.filter(
            customer=request.user,
            status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
        ).select_related("table"),
    })


@login_required
def customer_orders(request):
    orders = Order.objects.filter(customer=request.user).prefetch_related("items__product", "table")
    profile = ensure_user_profile(request.user)
    return render(request, "cafe/customer_orders.html", {
        "orders": orders,
        "loyalty_points": profile.loyalty_points,
        "loyalty_transactions": request.user.loyalty_transactions.select_related("order")[:20],
        "available_tables": CafeTable.objects.filter(status="available").exclude(
            reservations__status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
            reservations__reserved_at__lte=timezone.now(),
            reservations__ends_at__gt=timezone.now(),
        ).distinct(),
    })


@login_required
def request_table_change(request, order_id):
    if request.method != "POST":
        return redirect("customer_orders")

    try:
        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update(),
                pk=order_id,
                customer=request.user,
                status__in=("new", "preparing", "served"),
            )
            target_table = get_object_or_404(
                CafeTable.objects.select_for_update(),
                pk=request.POST.get("table_id"),
                status="available",
            )
            if target_table.pk == order.table_id:
                messages.error(request, "Đây là bàn hiện tại của đơn hàng.")
                return redirect("customer_orders")
            now = timezone.now()
            if target_table.reservations.filter(
                status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
                reserved_at__lte=now,
                ends_at__gt=now,
            ).exists():
                messages.error(request, f"Bàn {target_table.number} đang được đặt.")
                return redirect("customer_orders")
            if order.table_change_requests.filter(
                status=TableChangeRequest.Statuses.PENDING
            ).exists():
                messages.error(request, "Yêu cầu đổi bàn của đơn này đang chờ xử lý.")
                return redirect("customer_orders")
            TableChangeRequest.objects.create(
                order=order,
                requested_table=target_table,
            )
    except IntegrityError:
        messages.error(request, "Yêu cầu đổi bàn của đơn này đã được gửi và đang chờ xử lý.")
        return redirect("customer_orders")

    messages.success(request, "Đã gửi yêu cầu đổi bàn. Vui lòng chờ nhân viên xác nhận.")
    return redirect("customer_orders")


@login_required
def reports(request):
    if not can_manage_store(request.user):
        return redirect("customer_home")

    today = timezone.localdate()
    paid_orders = Order.objects.filter(status="paid")
    product_totals = {}
    for item in OrderItem.objects.filter(order__status="paid").select_related("product"):
        product = product_totals.setdefault(item.product.name, {"quantity": 0, "revenue": Decimal("0")})
        product["quantity"] += item.quantity
        product["revenue"] += item.subtotal
    top_products = [
        {"product__name": name, **totals}
        for name, totals in sorted(
            product_totals.items(),
            key=lambda entry: entry[1]["quantity"],
            reverse=True,
        )[:10]
    ]
    period_start = today - timedelta(days=29)
    payment_totals = OrderPayment.objects.filter(
        created_at__date__gte=period_start,
        created_at__date__lte=today,
    ).values("created_at__date", "payment_type").annotate(total=Sum("amount"))
    revenue_by_date = {}
    for payment in payment_totals:
        day = payment["created_at__date"]
        amount = payment["total"]
        if payment["payment_type"] == OrderPayment.Types.REFUND:
            amount = -amount
        revenue_by_date[day] = revenue_by_date.get(day, Decimal("0")) + amount
    legacy_paid_orders = paid_orders.filter(
        payments__isnull=True,
        created_at__date__gte=period_start,
        created_at__date__lte=today,
    ).prefetch_related("items")
    for order in legacy_paid_orders:
        day = order.created_at.date()
        revenue_by_date[day] = revenue_by_date.get(day, Decimal("0")) + order.total

    revenue_by_day = []
    for day in reversed(range(30)):
        current_day = today - timedelta(days=day)
        revenue_by_day.append({
            "day": current_day,
            "revenue": revenue_by_date.get(current_day, Decimal("0")),
        })
    period_revenue = sum(revenue_by_date.values(), Decimal("0"))
    period_expenses = Expense.objects.filter(spent_at__gte=period_start, spent_at__lte=today)
    period_expense_total = period_expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    period_cost_of_goods = StockMovement.objects.filter(
        source=StockMovement.Sources.SALE,
        direction=StockMovement.Directions.OUT,
        created_at__date__gte=period_start,
        created_at__date__lte=today,
    ).aggregate(total=Sum(F("quantity") * F("unit_cost")))["total"] or Decimal("0")
    period_inventory_returns = StockMovement.objects.filter(
        source=StockMovement.Sources.RETURN,
        direction=StockMovement.Directions.IN,
        created_at__date__gte=period_start,
        created_at__date__lte=today,
    ).aggregate(total=Sum(F("quantity") * F("unit_cost")))["total"] or Decimal("0")
    period_cost_of_goods -= period_inventory_returns
    period_payroll = sum(
        (
            _shift_wage(registration)
            for registration in StaffShift.objects.filter(
                shift__date__gte=period_start,
                shift__date__lte=today,
                checked_in_at__isnull=False,
                checked_out_at__isnull=False,
            ).select_related("user__profile")
        ),
        Decimal("0"),
    )
    period_discounts = sum(
        (
            order.discount_amount + order.promotion_discount_amount
            for order in paid_orders.filter(
                Q(paid_at__date__gte=period_start, paid_at__date__lte=today)
                | Q(paid_at__isnull=True, created_at__date__gte=period_start, created_at__date__lte=today)
            ).prefetch_related("items")
        ),
        Decimal("0"),
    )
    return render(request, "cafe/reports.html", {
        "today": today,
        "today_revenue": _revenue_for_period(today, today),
        "paid_order_count": paid_orders.count(),
        "top_products": top_products,
        "revenue_by_day": revenue_by_day,
        "period_expenses": period_expense_total,
        "period_cost_of_goods": period_cost_of_goods,
        "period_revenue": period_revenue,
        "period_discounts": period_discounts,
        "period_payroll": period_payroll,
        "period_profit": (
            period_revenue
            - period_expense_total
            - period_cost_of_goods
            - period_payroll
        ),
    })


@login_required
def cart_add(request, product_id):
    if request.method != "POST":
        return redirect("customer_home")
    product = get_object_or_404(Product, id=product_id, available=True)
    cart = _get_cart(request)
    product_key = str(product.id)
    cart[product_key] = int(cart.get(product_key, 0)) + 1
    request.session["cart"] = cart
    messages.success(request, f"Đã thêm {product.name} vào giỏ hàng.")
    return redirect("customer_home")


@login_required
def cart_update(request, product_id):
    if request.method != "POST":
        return redirect("customer_home")
    cart = _get_cart(request)
    product_key = str(product_id)
    quantity = _safe_quantity(request.POST.get("quantity"), 0)
    if quantity:
        cart[product_key] = quantity
    else:
        cart.pop(product_key, None)
    request.session["cart"] = cart
    return redirect("customer_home")


@login_required
def cart_remove(request, product_id):
    if request.method != "POST":
        return redirect("customer_home")
    cart = _get_cart(request)
    cart.pop(str(product_id), None)
    request.session["cart"] = cart
    return redirect("customer_home")


def _promotion_for_checkout(code, subtotal, now):
    if not code:
        return None, Decimal("0")
    promotion = Promotion.objects.select_for_update().filter(code=code).first()
    if promotion is None or not promotion.active:
        raise ValidationError("Mã voucher không hợp lệ hoặc đã ngừng hoạt động.")
    if promotion.valid_from and now < promotion.valid_from:
        raise ValidationError("Voucher chưa có hiệu lực.")
    if promotion.valid_until and now > promotion.valid_until:
        raise ValidationError("Voucher đã hết hạn.")
    if subtotal < promotion.minimum_order:
        raise ValidationError(
            f"Đơn hàng cần tối thiểu {promotion.minimum_order:,.0f} đ để dùng voucher."
        )
    if promotion.usage_limit is not None and promotion.used_count >= promotion.usage_limit:
        raise ValidationError("Voucher đã hết lượt sử dụng.")
    return promotion, promotion.discount_for(subtotal)


@login_required
def checkout(request):
    if request.method != "POST":
        return redirect("customer_home")
    cart_items, total = _cart_details(request)
    if not cart_items:
        messages.error(request, "Giỏ hàng đang trống.")
        return redirect("customer_home")
    try:
        points_to_redeem = int(request.POST.get("redeem_points", "0"))
    except (TypeError, ValueError):
        messages.error(request, "Số điểm đổi không hợp lệ.")
        return redirect("customer_home")
    if points_to_redeem < 0:
        messages.error(request, "Số điểm đổi không được âm.")
        return redirect("customer_home")
    promotion_code = request.POST.get("promotion_code", "").strip().upper()

    try:
        with transaction.atomic():
            table = get_object_or_404(
                CafeTable.objects.select_for_update(),
                id=request.POST.get("table"),
                status__in=("available", "reserved"),
            )
            now = timezone.now()
            if Reservation.objects.filter(
                table=table,
                status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
                reserved_at__lte=now,
                ends_at__gt=now,
            ).exists():
                messages.error(request, f"Bàn {table.number} đang được giữ chỗ.")
                return redirect("customer_home")
            profile = UserProfile.objects.select_for_update().get(user=request.user)
            promotion, promotion_discount = _promotion_for_checkout(
                promotion_code,
                total,
                now,
            )
            max_redeemable = min(
                profile.loyalty_points,
                int((total - promotion_discount) // LOYALTY_POINT_VALUE),
            )
            if points_to_redeem > max_redeemable:
                messages.error(
                    request,
                    f"Bạn có thể đổi tối đa {max_redeemable} điểm cho đơn hàng này.",
                )
                return redirect("customer_home")
            customer_name = request.POST.get("customer_name", request.user.username).strip()
            if not customer_name:
                customer_name = request.user.username
            order = Order.objects.create(
                table=table,
                customer=request.user,
                customer_name=customer_name[:100],
                status="new",
                promotion=promotion,
                promotion_discount_amount=promotion_discount,
                discount_amount=LOYALTY_POINT_VALUE * points_to_redeem,
                loyalty_points_redeemed=points_to_redeem,
            )
            OrderItem.objects.bulk_create([
                OrderItem(
                    order=order,
                    product=item["product"],
                    quantity=item["quantity"],
                    price=item["product"].price,
                )
                for item in cart_items
            ])
            table.status = "occupied"
            table.save(update_fields=["status"])
            if points_to_redeem:
                profile.loyalty_points -= points_to_redeem
                profile.save(update_fields=["loyalty_points"])
                LoyaltyTransaction.objects.create(
                    customer=request.user,
                    order=order,
                    transaction_type=LoyaltyTransaction.Types.REDEEM,
                    points=points_to_redeem,
                )
    except (ValidationError, UserProfile.DoesNotExist) as error:
        messages.error(
            request,
            " ".join(error.messages) if isinstance(error, ValidationError) else str(error),
        )
        return redirect("customer_home")
    request.session["cart"] = {}
    messages.success(
        request,
        f"Đặt món thành công! Đơn hàng #{order.id} - Tổng {order.total:,.0f} đ",
    )
    return redirect("customer_home")


@login_required
def create_reservation(request):
    if request.method != "POST":
        return redirect("customer_home")
    try:
        start = timezone.make_aware(
            datetime.strptime(request.POST.get("reserved_at", ""), "%Y-%m-%dT%H:%M"),
            timezone.get_current_timezone(),
        )
        end = timezone.make_aware(
            datetime.strptime(request.POST.get("ends_at", ""), "%Y-%m-%dT%H:%M"),
            timezone.get_current_timezone(),
        )
        guest_count = int(request.POST.get("guest_count", "1"))
        if start <= timezone.now():
            raise ValueError("Thời gian đặt bàn phải ở tương lai.")
        if end - start < timedelta(minutes=1) or end - start > timedelta(hours=4):
            raise ValueError("Thời lượng đặt bàn phải từ 1 phút đến tối đa 4 giờ.")
        customer_name = request.POST.get("customer_name", request.user.username).strip()
        if not customer_name:
            raise ValueError("Vui lòng nhập tên khách.")
        with transaction.atomic():
            table = get_object_or_404(
                CafeTable.objects.select_for_update(),
                pk=request.POST.get("table_id"),
            )
            if guest_count < 1 or guest_count > table.seats:
                raise ValueError(f"Bàn này chỉ nhận từ 1 đến {table.seats} khách.")
            if Reservation.objects.filter(
                table=table,
                status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
                reserved_at__lt=end,
                ends_at__gt=start,
            ).exists():
                raise ValueError("Bàn đã có người đặt trong khung giờ này.")
            Reservation.objects.create(
                customer=request.user,
                customer_name=customer_name[:100],
                phone=request.POST.get("phone", "").strip()[:20],
                table=table,
                reserved_at=start,
                ends_at=end,
                guest_count=guest_count,
                note=request.POST.get("note", "").strip()[:255],
            )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error) or "Thông tin đặt bàn không hợp lệ.")
        return redirect("customer_home")
    messages.success(request, "Đã gửi yêu cầu đặt bàn, vui lòng chờ cửa hàng xác nhận.")
    return redirect("customer_home")


@login_required
def cancel_reservation(request, reservation_id):
    if request.method != "POST":
        return redirect("customer_home")
    reservation = get_object_or_404(
        Reservation,
        pk=reservation_id,
        customer=request.user,
        status__in=(Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED),
    )
    reservation.status = Reservation.Statuses.CANCELLED
    reservation.save(update_fields=["status"])
    messages.success(request, "Đã hủy đặt bàn.")
    return redirect("customer_home")


@login_required
def manage_reservations(request):
    if not can_manage_store(request.user):
        return redirect("customer_home")
    if request.method == "POST":
        reservation = get_object_or_404(Reservation, pk=request.POST.get("reservation_id"))
        status = request.POST.get("status")
        if status not in (Reservation.Statuses.CONFIRMED, Reservation.Statuses.CANCELLED, Reservation.Statuses.COMPLETED):
            messages.error(request, "Trạng thái đặt bàn không hợp lệ.")
        elif reservation.status not in (Reservation.Statuses.PENDING, Reservation.Statuses.CONFIRMED):
            messages.error(request, "Đặt bàn đã kết thúc, không thể cập nhật.")
        elif status == Reservation.Statuses.COMPLETED and reservation.status != Reservation.Statuses.CONFIRMED:
            messages.error(request, "Chỉ có thể hoàn thành đặt bàn đã xác nhận.")
        else:
            reservation.status = status
            reservation.save(update_fields=["status"])
            messages.success(request, "Đã cập nhật đặt bàn.")
        return redirect("manage_reservations")
    reservations = Reservation.objects.select_related("customer", "table").all()
    return render(request, "cafe/reservations.html", {"reservations": reservations})


@login_required
def inventory(request):
    if not can_manage_finances(request.user):
        return redirect("customer_home")
    if request.method == "POST":
        try:
            quantity = Decimal(request.POST.get("quantity", ""))
            cost_text = request.POST.get("unit_cost", "").strip()
            unit_cost = Decimal(cost_text) if cost_text else None
            source = request.POST.get("source")
            direction = request.POST.get("direction")
            if source not in (StockMovement.Sources.PURCHASE, StockMovement.Sources.ADJUSTMENT):
                raise ValidationError("Loại giao dịch kho không hợp lệ.")
            if source == StockMovement.Sources.PURCHASE and direction != StockMovement.Directions.IN:
                raise ValidationError("Nhập hàng phải là giao dịch nhập kho.")
            if unit_cost is not None and not unit_cost.is_finite():
                raise ValidationError("Giá vốn không hợp lệ.")
            adjust_inventory(
                request.POST.get("ingredient_id"),
                direction,
                quantity,
                source,
                request.user,
                unit_cost=unit_cost,
                note=request.POST.get("note", "").strip()[:255],
            )
            messages.success(request, "Đã cập nhật kho.")
            return redirect("inventory")
        except (ValidationError, InvalidOperation, Ingredient.DoesNotExist, TypeError, ValueError) as error:
            messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else str(error))
    return render(request, "cafe/inventory.html", {
        "ingredients": Ingredient.objects.all(),
        "low_stock_ingredients": Ingredient.objects.filter(
            stock__lte=F("reorder_level")
        ).order_by("stock", "name"),
        "movements": StockMovement.objects.select_related("ingredient", "created_by")[:30],
    })


@login_required
def expenses(request):
    if not can_manage_finances(request.user):
        return redirect("customer_home")
    if request.method == "POST":
        try:
            amount = Decimal(request.POST.get("amount", ""))
            spent_at = datetime.strptime(request.POST.get("spent_at", ""), "%Y-%m-%d").date()
            category = request.POST.get("category", "").strip()
            if not category or len(category) > 100:
                raise ValueError("Tên khoản chi là bắt buộc và tối đa 100 ký tự.")
            if (
                not amount.is_finite()
                or amount <= 0
                or amount > Decimal("999999999999")
                or amount != amount.to_integral_value()
            ):
                raise ValueError("Số tiền phải lớn hơn 0.")
            Expense.objects.create(
                category=category,
                amount=amount,
                spent_at=spent_at,
                note=request.POST.get("note", "").strip()[:255],
                created_by=request.user,
            )
            messages.success(request, "Đã ghi nhận khoản chi.")
            return redirect("expenses")
        except (ValueError, InvalidOperation) as error:
            messages.error(request, str(error) or "Thông tin khoản chi không hợp lệ.")
    return render(request, "cafe/expenses.html", {
        "expenses": Expense.objects.select_related("created_by")[:100],
        "today": timezone.localdate(),
    })


@login_required
def attendance(request):
    if not can_register_shifts(request.user):
        return redirect("customer_home")
    if request.method == "POST":
        shift_registration = get_object_or_404(
            StaffShift.objects.select_related("shift"),
            pk=request.POST.get("registration_id"),
            **({} if can_manage_attendance(request.user) else {"user": request.user}),
        )
        action = request.POST.get("action")
        today = timezone.localdate()
        if shift_registration.shift.date != today:
            messages.error(request, "Chỉ có thể chấm công trong ngày làm việc đã đăng ký.")
        elif action == "check_in" and shift_registration.checked_in_at is None:
            shift_registration.checked_in_at = timezone.now()
            shift_registration.save(update_fields=["checked_in_at"])
            messages.success(request, "Đã ghi nhận giờ vào.")
        elif action == "check_out" and shift_registration.checked_in_at and not shift_registration.checked_out_at:
            shift_registration.checked_out_at = timezone.now()
            shift_registration.save(update_fields=["checked_out_at"])
            messages.success(request, "Đã ghi nhận giờ ra.")
        else:
            messages.error(request, "Thao tác chấm công không hợp lệ hoặc đã thực hiện.")
        return redirect("attendance")
    shifts = StaffShift.objects.select_related("user", "shift")
    if not can_manage_attendance(request.user):
        shifts = shifts.filter(user=request.user)
    registrations = list(shifts.order_by("-shift__date", "shift__start_time"))
    monthly_wage_total = Decimal("0")
    today = timezone.localdate()
    month_start = today.replace(day=1)
    if today.month == 12:
        next_month = today.replace(year=today.year + 1, month=1, day=1)
    else:
        next_month = today.replace(month=today.month + 1, day=1)
    for registration in registrations:
        registration.worked_hours = None
        registration.worked_wage = None
        if registration.checked_in_at and registration.checked_out_at:
            worked_seconds = max(
                0,
                (registration.checked_out_at - registration.checked_in_at).total_seconds(),
            )
            worked_hours = Decimal(str(worked_seconds)) / Decimal("3600")
            registration.worked_hours = float(worked_hours)
            registration.worked_wage = _shift_wage(registration)
            if month_start <= registration.shift.date < next_month:
                monthly_wage_total += registration.worked_wage
    return render(request, "cafe/attendance.html", {
        "registrations": registrations,
        "today": today,
        "monthly_wage_total": monthly_wage_total,
        "total_worked_hours": sum(
            (registration.worked_hours or 0) for registration in registrations
        ),
    })


def user_login(request):
    if request.user.is_authenticated:
        return redirect("role_home")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        return redirect("role_home")
    return render(request, "cafe/login.html", {"form": form, "title": "Đăng nhập"})


def signup(request):
    if request.user.is_authenticated:
        return redirect("role_home")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("customer_home")
    return render(request, "cafe/login.html", {"form": form, "title": "Đăng ký tài khoản khách"})


def user_logout(request):
    logout(request)
    return redirect("user_login")
