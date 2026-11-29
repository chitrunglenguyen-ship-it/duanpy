from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from .models import (
    CafeTable,
    Ingredient,
    LoyaltyTransaction,
    Order,
    OrderItem,
    OrderPayment,
    Promotion,
    ProductRecipe,
    StockMovement,
    TableChangeRequest,
    UserProfile,
)


LOYALTY_POINT_VALUE = Decimal("100")
LOYALTY_EARN_THRESHOLD = Decimal("10000")


def _profile_for(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile


@transaction.atomic
def adjust_inventory(ingredient_id, direction, quantity, source, user, unit_cost=None, note=""):
    ingredient = Ingredient.objects.select_for_update().get(pk=ingredient_id)
    quantity = Decimal(quantity)

    if not quantity.is_finite() or quantity <= 0 or quantity > Decimal("999999999.999"):
        raise ValidationError("Số lượng phải lớn hơn 0.")
    if direction == StockMovement.Directions.OUT and ingredient.stock < quantity:
        raise ValidationError(f"Nguyên liệu {ingredient.name} không đủ tồn kho.")
    if direction not in StockMovement.Directions.values:
        raise ValidationError("Chiều nhập/xuất kho không hợp lệ.")

    cost = ingredient.average_cost if unit_cost is None else Decimal(unit_cost)
    if not cost.is_finite() or cost < 0 or cost > Decimal("9999999999.99"):
        raise ValidationError("Giá vốn không được âm.")
    if quantity != quantity.quantize(Decimal("0.001")):
        raise ValidationError("Số lượng chỉ được nhập tối đa 3 chữ số thập phân.")
    if cost != cost.quantize(Decimal("0.01")):
        raise ValidationError("Giá vốn chỉ được nhập tối đa 2 chữ số thập phân.")

    if direction == StockMovement.Directions.IN:
        new_stock = ingredient.stock + quantity
        if source == StockMovement.Sources.PURCHASE:
            ingredient.average_cost = (
                ingredient.stock * ingredient.average_cost + quantity * cost
            ) / new_stock
        ingredient.stock = new_stock
    else:
        ingredient.stock -= quantity

    ingredient.save(update_fields=["stock", "average_cost"])
    return StockMovement.objects.create(
        ingredient=ingredient,
        direction=direction,
        source=source,
        quantity=quantity,
        unit_cost=cost,
        created_by=user,
        note=note,
    )


def _consume_order_inventory(order, actor):
    demand = defaultdict(Decimal)
    for item in OrderItem.objects.filter(order=order).select_related("product"):
        recipes = ProductRecipe.objects.filter(product=item.product).values(
            "ingredient_id", "quantity"
        )
        for recipe in recipes:
            demand[recipe["ingredient_id"]] += recipe["quantity"] * item.quantity

    ingredients = {
        ingredient.pk: ingredient
        for ingredient in Ingredient.objects.select_for_update()
        .filter(pk__in=demand)
        .order_by("pk")
    }
    for ingredient_id, quantity in demand.items():
        ingredient = ingredients[ingredient_id]
        if ingredient.stock < quantity:
            raise ValidationError(
                f"Không đủ {ingredient.name} để thanh toán đơn #{order.pk} "
                f"(cần {quantity} {ingredient.unit}, còn {ingredient.stock})."
            )

    for ingredient_id, quantity in demand.items():
        ingredient = ingredients[ingredient_id]
        ingredient.stock -= quantity
        ingredient.save(update_fields=["stock"])
        StockMovement.objects.create(
            ingredient=ingredient,
            source=StockMovement.Sources.SALE,
            direction=StockMovement.Directions.OUT,
            quantity=quantity,
            unit_cost=ingredient.average_cost,
            order=order,
            created_by=actor,
            note=f"Xuất nguyên liệu cho đơn #{order.pk}",
        )


def _return_order_inventory(order, actor):
    sale_movements = StockMovement.objects.filter(
        order=order,
        source=StockMovement.Sources.SALE,
        direction=StockMovement.Directions.OUT,
    ).select_related("ingredient").order_by("ingredient_id", "pk")
    for movement in sale_movements:
        ingredient = Ingredient.objects.select_for_update().get(pk=movement.ingredient_id)
        ingredient.stock += movement.quantity
        ingredient.save(update_fields=["stock"])
        StockMovement.objects.create(
            ingredient=ingredient,
            source=StockMovement.Sources.RETURN,
            direction=StockMovement.Directions.IN,
            quantity=movement.quantity,
            unit_cost=movement.unit_cost,
            order=order,
            created_by=actor,
            note=f"Hoàn nguyên liệu đơn #{order.pk}",
        )


def _settle_order(order, actor):
    if order.status == "paid":
        return order
    if order.status == "cancelled":
        raise ValidationError("Không thể thanh toán đơn hàng đã hủy.")

    if order.promotion_id:
        promotion = Promotion.objects.select_for_update().get(pk=order.promotion_id)
        if promotion.usage_limit is not None and promotion.used_count >= promotion.usage_limit:
            raise ValidationError("Voucher đã hết lượt sử dụng, không thể hoàn tất thanh toán.")
        promotion.used_count = F("used_count") + 1
        promotion.save(update_fields=["used_count"])

    if not order.inventory_consumed:
        _consume_order_inventory(order, actor)
        order.inventory_consumed = True

    if order.customer_id:
        points = int(order.total // LOYALTY_EARN_THRESHOLD)
        if points:
            profile = _profile_for(order.customer)
            profile.loyalty_points += points
            profile.save(update_fields=["loyalty_points"])
            LoyaltyTransaction.objects.create(
                customer=order.customer,
                order=order,
                transaction_type=LoyaltyTransaction.Types.EARN,
                points=points,
            )

    order.status = "paid"
    order.paid_at = timezone.now()
    order.save(update_fields=["status", "inventory_consumed", "paid_at"])
    return order


@transaction.atomic
def record_order_payment(order_id, amount, method, actor=None):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status in ("paid", "cancelled"):
        raise ValidationError("Đơn hàng đã kết thúc, không thể ghi nhận thanh toán.")
    if method not in OrderPayment.Methods.values:
        raise ValidationError("Phương thức thanh toán không hợp lệ.")
    try:
        amount = Decimal(amount)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Số tiền thanh toán không hợp lệ.")
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        raise ValidationError("Số tiền thanh toán phải là số nguyên lớn hơn 0.")
    if amount > order.outstanding_amount:
        raise ValidationError(
            f"Số tiền vượt quá số còn phải thanh toán ({order.outstanding_amount:,.0f} đ)."
        )

    outstanding = order.outstanding_amount
    OrderPayment.objects.create(
        order=order,
        amount=amount,
        method=method,
        created_by=actor,
    )
    if amount == outstanding:
        return _settle_order(order, actor)
    return order


@transaction.atomic
def mark_order_paid(order_id, actor=None):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status == "paid":
        return order
    if order.status == "cancelled":
        raise ValidationError("Không thể thanh toán đơn hàng đã hủy.")
    outstanding = order.outstanding_amount
    if outstanding > 0:
        OrderPayment.objects.create(
            order=order,
            amount=outstanding,
            method=OrderPayment.Methods.CASH,
            created_by=actor,
        )
    return _settle_order(order, actor)


@transaction.atomic
def cancel_order(order_id, actor=None):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status == "cancelled":
        return order

    profile = None
    earned = order.loyalty_transactions.filter(
        transaction_type=LoyaltyTransaction.Types.EARN
    ).first()
    if earned and order.customer_id:
        profile = _profile_for(order.customer)
        points_to_revoke = min(profile.loyalty_points, earned.points)
        if points_to_revoke:
            profile.loyalty_points -= points_to_revoke
            LoyaltyTransaction.objects.create(
                customer=order.customer,
                order=order,
                transaction_type=LoyaltyTransaction.Types.REVOKE,
                points=points_to_revoke,
            )

    redemption = order.loyalty_transactions.filter(
        transaction_type=LoyaltyTransaction.Types.REDEEM
    ).first()
    if redemption and order.customer_id:
        if profile is None:
            profile = _profile_for(order.customer)
        profile.loyalty_points += redemption.points
        LoyaltyTransaction.objects.create(
            customer=order.customer,
            order=order,
            transaction_type=LoyaltyTransaction.Types.REFUND,
            points=redemption.points,
        )
    if profile is not None:
        profile.save(update_fields=["loyalty_points"])

    received_by_method = order.payments.filter(
        payment_type=OrderPayment.Types.PAYMENT
    ).values("method").annotate(total=Sum("amount"))
    for payment in received_by_method:
        refunded = order.payments.filter(
            payment_type=OrderPayment.Types.REFUND,
            method=payment["method"],
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        refund_amount = payment["total"] - refunded
        if refund_amount > 0:
            OrderPayment.objects.create(
                order=order,
                amount=refund_amount,
                payment_type=OrderPayment.Types.REFUND,
                method=payment["method"],
                created_by=actor,
            )

    if order.inventory_consumed:
        _return_order_inventory(order, actor)
    if order.promotion_id and order.status == "paid":
        Promotion.objects.filter(pk=order.promotion_id, used_count__gt=0).update(
            used_count=F("used_count") - 1
        )

    order.status = "cancelled"
    order.save(update_fields=["status"])
    return order


@transaction.atomic
def resolve_table_change(request_id, actor, approve):
    change_request = (
        TableChangeRequest.objects.select_for_update()
        .select_related("order")
        .get(pk=request_id)
    )
    if change_request.status != TableChangeRequest.Statuses.PENDING:
        raise ValidationError("Yêu cầu đổi bàn này đã được xử lý.")

    if approve:
        order = Order.objects.select_for_update().get(pk=change_request.order_id)
        if order.status in ("paid", "cancelled"):
            raise ValidationError("Đơn hàng đã kết thúc, không thể đổi bàn.")
        if order.table_id == change_request.requested_table_id:
            raise ValidationError("Bàn khách yêu cầu chính là bàn hiện tại.")

        table_ids = sorted({order.table_id, change_request.requested_table_id})
        locked_tables = {
            table.pk: table
            for table in CafeTable.objects.select_for_update()
            .filter(pk__in=table_ids)
            .order_by("pk")
        }
        old_table = locked_tables[order.table_id]
        target_table = locked_tables[change_request.requested_table_id]
        if target_table.status != "available":
            raise ValidationError(f"Bàn {target_table.number} không còn trống.")

        now = timezone.now()
        if target_table.reservations.filter(
            status__in=("pending", "confirmed"),
            reserved_at__lte=now,
            ends_at__gt=now,
        ).exists():
            raise ValidationError(f"Bàn {target_table.number} đang được đặt.")

        order.table = target_table
        order.save(update_fields=["table"])
        target_table.status = "occupied"
        target_table.save(update_fields=["status"])
        if not old_table.orders.exclude(pk=order.pk).exclude(
            status__in=("paid", "cancelled")
        ).exists():
            old_table.status = "available"
            old_table.save(update_fields=["status"])
        change_request.status = TableChangeRequest.Statuses.APPROVED
    else:
        change_request.status = TableChangeRequest.Statuses.REJECTED

    change_request.resolved_at = timezone.now()
    change_request.resolved_by = actor
    change_request.save(update_fields=["status", "resolved_at", "resolved_by"])
    return change_request
