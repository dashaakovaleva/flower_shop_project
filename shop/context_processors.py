from django.utils import timezone


def global_context(request):
    """Общие данные для всех шаблонов: роль, корзина, текущая дата."""

    user = getattr(request, "user", None)
    cart = request.session.get("cart", {}) if hasattr(request, "session") else {}
    cart_count = 0
    for qty in cart.values() if cart else []:
        try:
            cart_count += int(qty)
        except (TypeError, ValueError):
            continue
    return {
        "today": timezone.localdate(),
        "cart_count": cart_count,
        "current_user_is_manager": bool(
            user and user.is_authenticated and getattr(user, "is_manager", False)
        ),
        "current_user_is_admin": bool(
            user and user.is_authenticated and getattr(user, "is_admin_role", False)
        ),
    }
