from decimal import Decimal, ROUND_HALF_UP

from django.contrib.auth.models import User
from django.db import models
from django.db.models import F, Q, Sum
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


class UserProfile(models.Model):
    class Roles(models.TextChoices):
        CUSTOMER = "customer", "Khách hàng"
        STAFF = "staff", "Nhân viên"
        MANAGER = "manager", "Quản lý"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=Roles.choices, default=Roles.CUSTOMER)
    phone = models.CharField(max_length=20, blank=True, verbose_name="Số điện thoại")
    loyalty_points = models.PositiveIntegerField(default=0, verbose_name="Điểm thưởng")
    hourly_wage = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name="Lương theo giờ",
    )

    class Meta:
        verbose_name = "Hồ sơ người dùng"
        verbose_name_plural = "Hồ sơ người dùng"
        constraints = [
            models.CheckConstraint(
                condition=Q(hourly_wage__gte=0),
                name="user_hourly_wage_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"


class ShiftSlot(models.Model):
    date = models.DateField(verbose_name="Ngày")
    start_time = models.TimeField(verbose_name="Giờ bắt đầu")
    end_time = models.TimeField(verbose_name="Giờ kết thúc")
    capacity = models.PositiveSmallIntegerField(default=1, verbose_name="Số nhân viên tối đa")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Ca làm việc"
        verbose_name_plural = "Ca làm việc"
        ordering = ["date", "start_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["date", "start_time", "end_time"],
                name="unique_shift_slot_time",
            ),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="shift_end_after_start",
            ),
            models.CheckConstraint(
                condition=Q(capacity__gte=1),
                name="shift_capacity_at_least_one",
            ),
        ]

    def __str__(self):
        return f"{self.date:%d/%m/%Y} · {self.start_time:%H:%M}–{self.end_time:%H:%M}"


def ensure_user_profile(user):
    try:
        return user.profile
    except UserProfile.DoesNotExist:
        profile = UserProfile.objects.create(user=user)
        user._profile_cache = profile
        return profile


class StaffShift(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="staff_shifts",
        verbose_name="Nhân viên",
    )
    shift = models.ForeignKey(
        ShiftSlot,
        on_delete=models.CASCADE,
        related_name="registrations",
        verbose_name="Ca làm việc",
    )
    registered_at = models.DateTimeField(auto_now_add=True, verbose_name="Ngày đăng ký")
    checked_in_at = models.DateTimeField(null=True, blank=True, verbose_name="Giờ vào")
    checked_out_at = models.DateTimeField(null=True, blank=True, verbose_name="Giờ ra")

    class Meta:
        verbose_name = "Đăng ký ca"
        verbose_name_plural = "Đăng ký ca"
        ordering = ["shift__date", "shift__start_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "shift"],
                name="unique_staff_shift_registration",
            ),
        ]

    def __str__(self):
        return f"{self.user.username} · {self.shift}"


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    ensure_user_profile(instance)


class Category(models.Model):
    name = models.CharField(max_length=100, verbose_name="Tên danh mục")
    class Meta:
        verbose_name = "Danh mục"
        verbose_name_plural = "Danh mục"
    def __str__(self): return self.name


class Product(models.Model):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products", verbose_name="Danh mục")
    name = models.CharField(max_length=120, verbose_name="Tên món")
    price = models.DecimalField(max_digits=12, decimal_places=0, verbose_name="Giá bán")
    image_url = models.URLField(blank=True, verbose_name="Link ảnh minh họa")
    available = models.BooleanField(default=True, verbose_name="Đang bán")
    class Meta:
        verbose_name = "Món"
        verbose_name_plural = "Món"
        ordering = ["category", "name"]
    def __str__(self): return self.name


class CafeTable(models.Model):
    STATUSES = [("available", "Trống"), ("occupied", "Đang phục vụ"), ("reserved", "Đã đặt")]
    number = models.CharField(max_length=20, unique=True, verbose_name="Số bàn")
    seats = models.PositiveSmallIntegerField(default=4, verbose_name="Số chỗ")
    status = models.CharField(max_length=20, choices=STATUSES, default="available", verbose_name="Trạng thái")
    class Meta:
        verbose_name = "Bàn"
        verbose_name_plural = "Bàn"
        ordering = ["number"]
    def __str__(self): return f"Bàn {self.number}"


class Promotion(models.Model):
    class DiscountTypes(models.TextChoices):
        PERCENT = "percent", "Phần trăm"
        FIXED = "fixed", "Số tiền"

    code = models.CharField(max_length=40, unique=True, verbose_name="Mã voucher")
    discount_type = models.CharField(
        max_length=10,
        choices=DiscountTypes.choices,
        default=DiscountTypes.PERCENT,
        verbose_name="Loại giảm giá",
    )
    discount_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name="Mức giảm (%) hoặc số tiền",
    )
    minimum_order = models.DecimalField(
        max_digits=12,
        decimal_places=0,
        default=0,
        verbose_name="Giá trị đơn tối thiểu",
    )
    maximum_discount = models.DecimalField(
        max_digits=12,
        decimal_places=0,
        null=True,
        blank=True,
        verbose_name="Giảm tối đa",
    )
    usage_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Số lượt sử dụng tối đa",
    )
    used_count = models.PositiveIntegerField(default=0, verbose_name="Đã sử dụng")
    valid_from = models.DateTimeField(null=True, blank=True, verbose_name="Có hiệu lực từ")
    valid_until = models.DateTimeField(null=True, blank=True, verbose_name="Có hiệu lực đến")
    active = models.BooleanField(default=True, verbose_name="Đang hoạt động")

    class Meta:
        verbose_name = "Voucher"
        verbose_name_plural = "Voucher"
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_value__gt=0),
                name="promotion_discount_positive",
            ),
            models.CheckConstraint(
                condition=~Q(discount_type="percent") | Q(discount_value__lte=100),
                name="promotion_percent_at_most_100",
            ),
            models.CheckConstraint(
                condition=Q(minimum_order__gte=0),
                name="promotion_minimum_order_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(maximum_discount__isnull=True) | Q(maximum_discount__gt=0),
                name="promotion_maximum_discount_positive",
            ),
        ]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def discount_for(self, subtotal):
        if self.discount_type == self.DiscountTypes.PERCENT:
            discount = (subtotal * self.discount_value / Decimal("100")).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        else:
            discount = self.discount_value.quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        if self.maximum_discount is not None:
            discount = min(discount, self.maximum_discount)
        return min(discount, subtotal)


class Order(models.Model):
    STATUSES = [("new", "Mới"), ("preparing", "Đang pha chế"), ("served", "Đã phục vụ"), ("paid", "Đã thanh toán"), ("cancelled", "Đã hủy")]
    table = models.ForeignKey(CafeTable, on_delete=models.PROTECT, related_name="orders", verbose_name="Bàn")
    customer = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="orders",
        blank=True,
        null=True,
        verbose_name="Khách hàng",
    )
    customer_name = models.CharField(max_length=100, blank=True, verbose_name="Tên khách")
    status = models.CharField(max_length=20, choices=STATUSES, default="new", verbose_name="Trạng thái")
    created_at = models.DateTimeField(default=timezone.now, verbose_name="Ngày tạo")
    paid_at = models.DateTimeField(null=True, blank=True, verbose_name="Thời gian thanh toán")
    discount_amount = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name="Giảm giá")
    promotion = models.ForeignKey(
        Promotion,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
        verbose_name="Voucher",
    )
    promotion_discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=0,
        default=0,
        verbose_name="Giảm giá voucher",
    )
    loyalty_points_redeemed = models.PositiveIntegerField(default=0, verbose_name="Điểm đã dùng")
    inventory_consumed = models.BooleanField(default=False, verbose_name="Đã trừ kho")
    class Meta:
        verbose_name = "Đơn hàng"
        verbose_name_plural = "Đơn hàng"
        ordering = ["-created_at"]
    @property
    def total(self):
        return max(
            Decimal("0"),
            sum((item.subtotal for item in self.items.all()), Decimal("0"))
            - self.discount_amount
            - self.promotion_discount_amount,
        )

    @property
    def paid_amount(self):
        return self.payments.filter(payment_type=OrderPayment.Types.PAYMENT).aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0")

    @property
    def outstanding_amount(self):
        return max(Decimal("0"), self.total - self.paid_amount)

    def __str__(self): return f"Hóa đơn #{self.pk} - {self.table}"


class OrderPayment(models.Model):
    class Types(models.TextChoices):
        PAYMENT = "payment", "Thanh toán"
        REFUND = "refund", "Hoàn tiền"

    class Methods(models.TextChoices):
        CASH = "cash", "Tiền mặt"
        TRANSFER = "transfer", "Chuyển khoản"
        CARD = "card", "Thẻ"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name="Số tiền")
    payment_type = models.CharField(
        max_length=10,
        choices=Types.choices,
        default=Types.PAYMENT,
        verbose_name="Loại giao dịch",
    )
    method = models.CharField(
        max_length=10,
        choices=Methods.choices,
        default=Methods.CASH,
        verbose_name="Phương thức",
    )
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Thanh toán hóa đơn"
        verbose_name_plural = "Thanh toán hóa đơn"
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="order_payment_amount_positive",
            ),
        ]

    def __str__(self):
        return f"Đơn #{self.order_id} · {self.amount:,.0f} đ"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    quantity = models.PositiveIntegerField(default=1, verbose_name="Số lượng")
    price = models.DecimalField(max_digits=12, decimal_places=0, verbose_name="Đơn giá")
    @property
    def subtotal(self): return self.price * self.quantity
    def __str__(self): return f"{self.product.name} x{self.quantity}"


class TableChangeRequest(models.Model):
    class Statuses(models.TextChoices):
        PENDING = "pending", "Chờ duyệt"
        APPROVED = "approved", "Đã duyệt"
        REJECTED = "rejected", "Từ chối"

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="table_change_requests",
        verbose_name="Đơn hàng",
    )
    requested_table = models.ForeignKey(
        CafeTable,
        on_delete=models.PROTECT,
        related_name="table_change_requests",
        verbose_name="Bàn muốn chuyển",
    )
    status = models.CharField(
        max_length=12,
        choices=Statuses.choices,
        default=Statuses.PENDING,
        verbose_name="Trạng thái",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Thời gian yêu cầu")
    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name="Thời gian xử lý")
    resolved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_table_change_requests",
    )

    class Meta:
        verbose_name = "Yêu cầu đổi bàn"
        verbose_name_plural = "Yêu cầu đổi bàn"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["order"],
                condition=Q(status="pending"),
                name="unique_pending_table_change_per_order",
            ),
        ]

    def __str__(self):
        return f"Đơn #{self.order_id} → {self.requested_table}"


class Ingredient(models.Model):
    name = models.CharField(max_length=120, unique=True, verbose_name="Tên nguyên liệu")
    unit = models.CharField(max_length=30, verbose_name="Đơn vị")
    stock = models.DecimalField(max_digits=12, decimal_places=3, default=0, verbose_name="Tồn kho")
    reorder_level = models.DecimalField(max_digits=12, decimal_places=3, default=0, verbose_name="Mức cảnh báo")
    average_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="Giá vốn/đơn vị")

    class Meta:
        verbose_name = "Nguyên liệu"
        verbose_name_plural = "Nguyên liệu"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=Q(stock__gte=0), name="ingredient_stock_nonnegative"),
            models.CheckConstraint(condition=Q(reorder_level__gte=0), name="ingredient_reorder_nonnegative"),
            models.CheckConstraint(condition=Q(average_cost__gte=0), name="ingredient_cost_nonnegative"),
        ]

    @property
    def is_low_stock(self):
        return self.stock <= self.reorder_level

    def __str__(self):
        return self.name


class ProductRecipe(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="recipe_items", verbose_name="Món")
    ingredient = models.ForeignKey(Ingredient, on_delete=models.PROTECT, related_name="recipes", verbose_name="Nguyên liệu")
    quantity = models.DecimalField(max_digits=10, decimal_places=3, verbose_name="Lượng cho một món")

    class Meta:
        verbose_name = "Định lượng món"
        verbose_name_plural = "Định lượng món"
        constraints = [
            models.UniqueConstraint(fields=["product", "ingredient"], name="unique_product_ingredient_recipe"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="recipe_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.product} · {self.ingredient}"


class StockMovement(models.Model):
    class Sources(models.TextChoices):
        PURCHASE = "purchase", "Nhập hàng"
        ADJUSTMENT = "adjustment", "Điều chỉnh"
        SALE = "sale", "Xuất bán"
        RETURN = "return", "Hoàn kho"

    class Directions(models.TextChoices):
        IN = "in", "Nhập"
        OUT = "out", "Xuất"

    ingredient = models.ForeignKey(Ingredient, on_delete=models.PROTECT, related_name="movements")
    source = models.CharField(max_length=20, choices=Sources.choices)
    direction = models.CharField(max_length=3, choices=Directions.choices)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_movements")
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Giao dịch kho"
        verbose_name_plural = "Giao dịch kho"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="stock_movement_quantity_positive"),
            models.CheckConstraint(condition=Q(unit_cost__gte=0), name="stock_movement_cost_nonnegative"),
        ]

    def __str__(self):
        return f"{self.get_direction_display()} {self.ingredient} · {self.quantity}"


class Reservation(models.Model):
    class Statuses(models.TextChoices):
        PENDING = "pending", "Chờ xác nhận"
        CONFIRMED = "confirmed", "Đã xác nhận"
        CANCELLED = "cancelled", "Đã hủy"
        COMPLETED = "completed", "Đã hoàn thành"

    customer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reservations")
    customer_name = models.CharField(max_length=100, verbose_name="Tên khách")
    phone = models.CharField(max_length=20, blank=True, verbose_name="Số điện thoại")
    table = models.ForeignKey(CafeTable, on_delete=models.PROTECT, related_name="reservations", verbose_name="Bàn")
    reserved_at = models.DateTimeField(verbose_name="Thời gian bắt đầu")
    ends_at = models.DateTimeField(verbose_name="Thời gian kết thúc")
    guest_count = models.PositiveSmallIntegerField(default=1, verbose_name="Số khách")
    status = models.CharField(max_length=20, choices=Statuses.choices, default=Statuses.PENDING, verbose_name="Trạng thái")
    note = models.CharField(max_length=255, blank=True, verbose_name="Ghi chú")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Đặt bàn"
        verbose_name_plural = "Đặt bàn"
        ordering = ["reserved_at"]
        constraints = [
            models.CheckConstraint(condition=Q(ends_at__gt=F("reserved_at")), name="reservation_end_after_start"),
            models.CheckConstraint(condition=Q(guest_count__gte=1), name="reservation_guest_count_positive"),
        ]

    def __str__(self):
        return f"{self.customer_name} · {self.table} · {self.reserved_at:%d/%m/%Y %H:%M}"


class Expense(models.Model):
    category = models.CharField(max_length=100, verbose_name="Khoản chi")
    amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name="Số tiền")
    spent_at = models.DateField(default=timezone.localdate, verbose_name="Ngày chi")
    note = models.CharField(max_length=255, blank=True, verbose_name="Ghi chú")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Chi phí"
        verbose_name_plural = "Chi phí"
        ordering = ["-spent_at", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="expense_amount_positive"),
        ]

    def __str__(self):
        return f"{self.category} · {self.amount:,.0f} đ"


class LoyaltyTransaction(models.Model):
    class Types(models.TextChoices):
        EARN = "earn", "Tích điểm"
        REDEEM = "redeem", "Đổi điểm"
        REFUND = "refund", "Hoàn điểm"
        REVOKE = "revoke", "Thu hồi điểm"

    customer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="loyalty_transactions")
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="loyalty_transactions")
    transaction_type = models.CharField(max_length=10, choices=Types.choices)
    points = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Giao dịch điểm"
        verbose_name_plural = "Giao dịch điểm"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(points__gt=0), name="loyalty_transaction_points_positive"),
            models.UniqueConstraint(
                fields=["order", "transaction_type"],
                condition=Q(order__isnull=False),
                name="unique_order_loyalty_transaction_type",
            ),
        ]

    def __str__(self):
        return f"{self.customer.username} · {self.get_transaction_type_display()} · {self.points}"