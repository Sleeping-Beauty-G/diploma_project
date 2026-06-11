from django.db import transaction

from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from products.models import ProductInfo
from .models import Cart, CartItem, Order, OrderItem
from .serializers import (
    CartItemSerializer,
    CartSerializer,
    OrderSerializer,
)
from .tasks import send_order_email_task
from .services.order_service import OrderService


class IsClient(permissions.BasePermission):
    def has_permission(self, request, view):
        return (
            request.user.is_authenticated
            and getattr(request.user, "role", None) == "client"
        )


class IsAdminOrSupplier(permissions.BasePermission):
    def has_permission(self, request, view):
        return (
            request.user.is_authenticated
            and getattr(request.user, "role", None)
            in ["admin", "supplier"]
        )


class CartItemViewSet(viewsets.ModelViewSet):
    serializer_class = CartItemSerializer
    permission_classes = [IsClient]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return CartItem.objects.none()

        return CartItem.objects.filter(
            cart__user=self.request.user
        ).select_related("product_info")

    def perform_create(self, serializer):
        cart, _ = Cart.objects.get_or_create(user=self.request.user)
        serializer.save(cart=cart)


class CartViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CartSerializer
    permission_classes = [IsClient]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Cart.objects.none()

        return Cart.objects.filter(user=self.request.user).prefetch_related(
            "items__product_info"
        )


class OrderViewSet(viewsets.ModelViewSet):
    serializer_class = OrderSerializer

    def get_permissions(self):
        if self.action in ["checkout", "create"]:
            permission_classes = [IsClient]

        elif self.action == "change_status":
            permission_classes = [IsAdminOrSupplier]

        else:
            permission_classes = [permissions.IsAuthenticated]

        return [permission() for permission in permission_classes]

    def get_queryset(self):
        user = self.request.user

        if not user.is_authenticated:
            return Order.objects.none()

        if user.role == "client":
            return Order.objects.filter(
                user=user
            ).prefetch_related("items")

        elif user.role == "supplier":
            return Order.objects.filter(
                items__product_info__supplier__user=user
            ).distinct().prefetch_related("items")

        elif user.role == "admin":
            return Order.objects.all().prefetch_related("items")

        return Order.objects.none()

    @action(detail=False, methods=["post"])
    def checkout(self, request):
        user = request.user
        address = request.data.get("address")

        if not address:
            return Response(
                {"error": "Address required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cart = Cart.objects.prefetch_related(
            "items__product_info"
        ).filter(user=user).first()

        if not cart or not cart.items.exists():
            return Response(
                {"error": "Cart is empty"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():

            order = OrderService.create_order(user, cart, address)

            for item in cart.items.all():

                product_info = ProductInfo.objects.select_for_update().get(
                    id=item.product_info.id
                )

                if product_info.quantity < item.quantity:
                    return Response(
                        {
                            "error": (
                                f"Not enough stock for "
                                f"{product_info.product.name}"
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                product_info.quantity -= item.quantity
                product_info.save()

                OrderItem.objects.create(
                    order=order,
                    product_info=product_info,
                    quantity=item.quantity,
                    price=product_info.price,
                )

            cart.items.all().delete()

        send_order_email_task.delay(user.email, order.id)

        return Response(
            {
                "status": "order created",
                "order_id": order.id,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=True,
        methods=["patch"],
        permission_classes=[IsAdminOrSupplier],
    )
    def change_status(self, request, pk=None):
        order = self.get_object()
        new_status = request.data.get("status")

        if new_status not in Order.Status.values:
            return Response(
                {"error": "Invalid status"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if request.user.role == "supplier":
            has_supplier_items = order.items.filter(
                product_info__supplier__user=request.user
            ).exists()

            if not has_supplier_items:
                return Response(
                    {"error": "You cannot modify this order"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        order.status = new_status
        order.save()

        return Response(
            {"status": "updated"},
            status=status.HTTP_200_OK,
        )