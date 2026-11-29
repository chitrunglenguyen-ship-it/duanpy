from django.core.management.base import BaseCommand
from django.contrib.auth.models import Group, Permission

class Command(BaseCommand):
    help = "Tạo nhóm quyền Quản lý và Nhân viên"

    def handle(self, *args, **options):
        manager, _ = Group.objects.get_or_create(name="Quản lý")
        staff, _ = Group.objects.get_or_create(name="Nhân viên")

        cafe_apps = ["category", "product", "cafetable", "order", "orderitem"]
        manager.permissions.set(Permission.objects.filter(content_type__app_label="cafe", content_type__model__in=cafe_apps))
        employee_codes = ["view_product", "view_cafetable", "view_order", "add_order", "change_order", "view_orderitem", "add_orderitem", "change_orderitem"]
        staff.permissions.set(Permission.objects.filter(codename__in=employee_codes, content_type__app_label="cafe"))
        self.stdout.write(self.style.SUCCESS("Da tao nhom Quan ly va Nhan vien."))