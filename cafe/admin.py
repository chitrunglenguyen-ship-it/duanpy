from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, User
from django.contrib.auth.forms import UserCreationForm
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path
from django import forms
from .models import (
    Category,
    Expense,
    Ingredient,
    LoyaltyTransaction,
    Product,
    ProductRecipe,
    CafeTable,
    Order,
    OrderItem,
    OrderPayment,
    Promotion,
    Reservation,
    ShiftSlot,
    StaffShift,
    StockMovement,
    TableChangeRequest,
    UserProfile,
)
from .services import resolve_table_change


class CreateStaffForm(UserCreationForm):
    phone = forms.CharField(
        label="Số điện thoại",
        max_length=20,
        required=False,
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "phone")

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            user.profile.role = UserProfile.Roles.STAFF
            user.profile.phone = self.cleaned_data.get("phone", "")
            user.profile.save(update_fields=["role", "phone"])
        return user

class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    fields = ("role", "phone", "loyalty_points", "hourly_wage")

class CafeUserAdmin(UserAdmin):
    inlines = (UserProfileInline,)

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "tao-nhan-vien/",
                self.admin_site.admin_view(self.create_staff_view),
                name="cafe_create_staff",
            ),
        ]
        return custom_urls + urls

    def create_staff_view(self, request):
        if not (
            request.user.is_superuser
            or getattr(getattr(request.user, "profile", None), "role", None) == "manager"
        ):
            raise PermissionDenied

        if request.method == "POST":
            form = CreateStaffForm(request.POST)
            if form.is_valid():
                staff = form.save()
                try:
                    staff.groups.add(Group.objects.get(name="Nhân viên"))
                except Group.DoesNotExist:
                    pass
                messages.success(request, f"Đã tạo tài khoản nhân viên {staff.username}.")
                return redirect("admin:auth_user_changelist")
        else:
            form = CreateStaffForm()

        return render(
            request,
            "admin/create_staff.html",
            {
                "title": "Tạo tài khoản nhân viên",
                "form": form,
                "opts": self.model._meta,
            },
        )

admin.site.unregister(User)
admin.site.register(User, CafeUserAdmin)

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    search_fields = ("name",)


class ProductRecipeInline(admin.TabularInline):
    model = ProductRecipe
    extra = 1


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "available")
    fields = ("category", "name", "price", "image_url", "available")
    list_filter = ("category", "available")
    search_fields = ("name",)
    inlines = (ProductRecipeInline,)


@admin.register(Ingredient)
class IngredientAdmin(admin.ModelAdmin):
    list_display = ("name", "unit", "stock", "reorder_level", "average_cost", "stock_warning")
    search_fields = ("name",)
    readonly_fields = ("stock", "average_cost")

    @admin.display(description="Cảnh báo", boolean=True)
    def stock_warning(self, obj):
        return obj.is_low_stock


@admin.register(ProductRecipe)
class ProductRecipeAdmin(admin.ModelAdmin):
    list_display = ("product", "ingredient", "quantity")
    list_filter = ("product",)
    search_fields = ("product__name", "ingredient__name")


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("ingredient", "source", "direction", "quantity", "unit_cost", "order", "created_at")
    list_filter = ("source", "direction", "created_at")
    readonly_fields = ("ingredient", "source", "direction", "quantity", "unit_cost", "order", "note", "created_by", "created_at")
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(CafeTable)
class CafeTableAdmin(admin.ModelAdmin):
    list_display = ("number", "seats", "status")
    list_filter = ("status",)

class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 1

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "table", "customer_name", "status", "created_at")
    list_filter = ("status", "created_at")
    inlines = (OrderItemInline,)
    readonly_fields = (
        "status",
        "paid_at",
        "discount_amount",
        "promotion",
        "promotion_discount_amount",
        "loyalty_points_redeemed",
        "inventory_consumed",
    )


@admin.register(Promotion)
class PromotionAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "discount_type",
        "discount_value",
        "used_count",
        "usage_limit",
        "active",
        "valid_from",
        "valid_until",
    )
    list_filter = ("active", "discount_type")
    search_fields = ("code",)
    readonly_fields = ("used_count",)


@admin.register(OrderPayment)
class OrderPaymentAdmin(admin.ModelAdmin):
    list_display = ("order", "amount", "payment_type", "method", "created_by", "created_at")
    list_filter = ("payment_type", "method", "created_at")
    readonly_fields = ("order", "amount", "payment_type", "method", "created_by", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("customer_name", "phone", "table", "reserved_at", "ends_at", "guest_count", "status")
    list_filter = ("status", "reserved_at")
    search_fields = ("customer_name", "phone", "table__number")


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("category", "amount", "spent_at", "created_by")
    list_filter = ("spent_at", "category")
    search_fields = ("category", "note")


@admin.register(LoyaltyTransaction)
class LoyaltyTransactionAdmin(admin.ModelAdmin):
    list_display = ("customer", "transaction_type", "points", "order", "created_at")
    list_filter = ("transaction_type", "created_at")
    search_fields = ("customer__username", "customer__first_name", "customer__last_name")
    readonly_fields = ("customer", "transaction_type", "points", "order", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

class StaffShiftInline(admin.TabularInline):
    model = StaffShift
    extra = 0
    autocomplete_fields = ("user",)

@admin.register(ShiftSlot)
class ShiftSlotAdmin(admin.ModelAdmin):
    list_display = ("date", "start_time", "end_time", "capacity", "registered_count")
    list_filter = ("date",)
    inlines = (StaffShiftInline,)

    @admin.display(description="Đã đăng ký")
    def registered_count(self, obj):
        return obj.registrations.count()

@admin.register(StaffShift)
class StaffShiftAdmin(admin.ModelAdmin):
    list_display = ("user", "shift", "registered_at", "checked_in_at", "checked_out_at")
    list_filter = ("shift__date",)
    search_fields = ("user__username", "user__first_name", "user__last_name")


@admin.register(TableChangeRequest)
class TableChangeRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "order",
        "customer_name",
        "current_table",
        "requested_table",
        "status",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("order__customer_name", "order__customer__username", "requested_table__number")
    readonly_fields = (
        "order",
        "requested_table",
        "status",
        "created_at",
        "resolved_at",
        "resolved_by",
    )
    actions = ("approve_requests", "reject_requests")

    def has_add_permission(self, request):
        return False

    @admin.display(description="Khách hàng")
    def customer_name(self, obj):
        return obj.order.customer_name or "Khách lẻ"

    @admin.display(description="Bàn hiện tại")
    def current_table(self, obj):
        return obj.order.table

    @admin.action(description="Duyệt yêu cầu đổi bàn đã chọn")
    def approve_requests(self, request, queryset):
        self._resolve_selected(request, queryset, approve=True)

    @admin.action(description="Từ chối yêu cầu đổi bàn đã chọn")
    def reject_requests(self, request, queryset):
        self._resolve_selected(request, queryset, approve=False)

    def _resolve_selected(self, request, queryset, approve):
        resolved = 0
        errors = []
        for change_request in queryset:
            try:
                resolve_table_change(change_request.pk, request.user, approve)
                resolved += 1
            except ValidationError as error:
                errors.extend(error.messages)
        if resolved:
            action = "đã duyệt" if approve else "đã từ chối"
            self.message_user(request, f"{resolved} yêu cầu {action}.", messages.SUCCESS)
        for error in errors:
            self.message_user(request, error, messages.ERROR)


admin.site.index_template = "admin/cafe_index.html"