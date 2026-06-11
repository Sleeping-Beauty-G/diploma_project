from rest_framework import serializers
from .models import Cart, CartItem, Order, OrderItem


class CartItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = CartItem
        fields = ["id", "product_info", "quantity"]


class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(many=True, read_only=True)

    class Meta:
        model = Cart
        fields = ["id", "items"]


class OrderItemSerializer(serializers.ModelSerializer):
    total_price = serializers.SerializerMethodField()

    supplier_name = serializers.CharField(
        source="product_info.supplier.name",
        read_only=True
    )

    product_name = serializers.CharField(
        source="product_info.product.name",
        read_only=True
    )

    class Meta:
        model = OrderItem
        fields = [
            "product_info",
            "product_name",
            "supplier_name",
            "quantity",
            "price",
            "total_price",
        ]

    def get_total_price(self, obj):
        return obj.price * obj.quantity


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    total_price = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["id", "address", "created_at", "status", "items", "total_price"]

    def get_total_price(self, obj):
        return sum(item.price * item.quantity for item in obj.items.all())
