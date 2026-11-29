from django.urls import path
from . import views

urlpatterns = [
    path("", views.role_home, name="role_home"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("nhan-vien/dang-ky-ca/", views.shift_signup, name="shift_signup"),
    path("quan-ly/don-hang/<int:order_id>/", views.update_order, name="update_order"),
    path("quan-ly/don-hang/<int:order_id>/thanh-toan-mot-phan/", views.split_payment, name="split_payment"),
    path("quan-ly/thanh-toan-ban/", views.checkout_table, name="checkout_table"),
    path("khach-hang/", views.customer_home, name="customer_home"),
    path("khach-hang/don-hang/", views.customer_orders, name="customer_orders"),
    path("khach-hang/don-hang/<int:order_id>/doi-ban/", views.request_table_change, name="request_table_change"),
    path("quan-ly/bao-cao/", views.reports, name="reports"),
    path("quan-ly/kho/", views.inventory, name="inventory"),
    path("quan-ly/chi-phi/", views.expenses, name="expenses"),
    path("quan-ly/dat-ban/", views.manage_reservations, name="manage_reservations"),
    path("nhan-vien/cham-cong/", views.attendance, name="attendance"),
    path("dat-ban/tao/", views.create_reservation, name="create_reservation"),
    path("dat-ban/huy/<int:reservation_id>/", views.cancel_reservation, name="cancel_reservation"),
    path("gio-hang/them/<int:product_id>/", views.cart_add, name="cart_add"),
    path("gio-hang/cap-nhat/<int:product_id>/", views.cart_update, name="cart_update"),
    path("gio-hang/xoa/<int:product_id>/", views.cart_remove, name="cart_remove"),
    path("gio-hang/thanh-toan/", views.checkout, name="checkout"),
    path("dang-nhap/", views.user_login, name="user_login"),
    path("dang-ky/", views.signup, name="signup"),
    path("dang-xuat/", views.user_logout, name="user_logout"),
]
