from django.core.management.base import BaseCommand

from cafe.models import Category, Product


class Command(BaseCommand):
    help = "Tao nhieu mon trong thuc don voi hinh anh minh hoa"

    def handle(self, *args, **options):
        menu = {
            "Ca phe": [
                ("Bac xiu", 32000, "https://images.unsplash.com/photo-1495474472287-4d71bcdd2085?auto=format&fit=crop&w=900&q=85"),
                ("Ca phe sua da", 29000, "https://images.unsplash.com/photo-1461023058943-07fcbe16d735?auto=format&fit=crop&w=900&q=85"),
                ("Americano", 35000, "https://images.unsplash.com/photo-1510707577719-ae7c14805e3a?auto=format&fit=crop&w=900&q=85"),
                ("Espresso", 30000, "https://images.unsplash.com/photo-1514432324607-a09d9b4aefdd?auto=format&fit=crop&w=900&q=85"),
                ("Capuchino", 39000, "https://images.unsplash.com/photo-1572442388796-11668a67e53d?auto=format&fit=crop&w=900&q=85"),
                ("Latte", 39000, "https://images.unsplash.com/photo-1570968915860-54d5c301fa9f?auto=format&fit=crop&w=900&q=85"),
            ],
            "Tra & Da xay": [
                ("Matcha da xay", 55000, "https://images.unsplash.com/photo-1515823064-d6e0c04616a7?auto=format&fit=crop&w=900&q=85"),
                ("Tra dao cam sa", 45000, "https://images.unsplash.com/photo-1556679343-c7306c1976bc?auto=format&fit=crop&w=900&q=85"),
                ("Tra vai", 45000, "https://images.unsplash.com/photo-1499638673689-79a0b5115d87?auto=format&fit=crop&w=900&q=85"),
                ("Tra xoai", 48000, "https://images.unsplash.com/photo-1544787219-7f47ccb76574?auto=format&fit=crop&w=900&q=85"),
                ("Chocolate da xay", 52000, "https://images.unsplash.com/photo-1572490122747-3968b75cc699?auto=format&fit=crop&w=900&q=85"),
            ],
            "Nuoc ep": [
                ("Nuoc ep cam", 42000, "https://images.unsplash.com/photo-1600271886742-f049cd451bba?auto=format&fit=crop&w=900&q=85"),
                ("Nuoc ep dua hau", 40000, "https://images.unsplash.com/photo-1589733955941-5eeaf752f6dd?auto=format&fit=crop&w=900&q=85"),
                ("Nuoc ep dua", 42000, "https://images.unsplash.com/photo-1546171753-97d7676e4602?auto=format&fit=crop&w=900&q=85"),
            ],
            "Banh & Snack": [
                ("Tiramisu", 55000, "https://images.unsplash.com/photo-1571877227200-a0d98ea607e9?auto=format&fit=crop&w=900&q=85"),
                ("Croissant", 35000, "https://images.unsplash.com/photo-1555507036-ab1f4038808a?auto=format&fit=crop&w=900&q=85"),
                ("Cheesecake", 52000, "https://images.unsplash.com/photo-1524351199678-941a58a3df50?auto=format&fit=crop&w=900&q=85"),
                ("Banh brownie", 39000, "https://images.unsplash.com/photo-1606313564200-e75d5e30476c?auto=format&fit=crop&w=900&q=85"),
            ],
        }

        created_count = 0
        for category_name, items in menu.items():
            category, _ = Category.objects.get_or_create(name=category_name)
            for name, price, image_url in items:
                _, created = Product.objects.update_or_create(
                    name=name,
                    defaults={
                        "category": category,
                        "price": price,
                        "image_url": image_url,
                        "available": True,
                    },
                )
                if created:
                    created_count += 1

        self.stdout.write(self.style.SUCCESS(f"Da cap nhat thuc don: {Product.objects.count()} mon; moi tao {created_count} mon."))
