from django.conf import settings
from django.urls import include, path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from shop.views.api import (
    CategoryViewSet,
    ComparisonAPIView,
    DashboardSummaryAPIView,
    ForecastNowAPIView,
    ForecastViewSet,
    MetricsAPIView,
    ModelRunViewSet,
    OrderViewSet,
    PeakDateViewSet,
    ProductViewSet,
    PromoPeriodViewSet,
    RealMarketRecordViewSet,
    RecommendationViewSet,
    SalesRecordViewSet,
    SupplierViewSet,
    TrainingJobViewSet,
    WalkForwardAPIView,
    WriteOffViewSet,
)

router = DefaultRouter()
router.register("categories", CategoryViewSet, basename="api-categories")
router.register("products", ProductViewSet, basename="api-products")
router.register("suppliers", SupplierViewSet, basename="api-suppliers")
router.register("orders", OrderViewSet, basename="api-orders")
router.register("sales", SalesRecordViewSet, basename="api-sales")
router.register("peaks", PeakDateViewSet, basename="api-peaks")
router.register("runs", ModelRunViewSet, basename="api-runs")
router.register("forecasts", ForecastViewSet, basename="api-forecasts")
router.register("recommendations", RecommendationViewSet, basename="api-recommendations")
router.register("real-market", RealMarketRecordViewSet, basename="api-real-market")
router.register("promos", PromoPeriodViewSet, basename="api-promos")
router.register("write-offs", WriteOffViewSet, basename="api-write-offs")
router.register("training-jobs", TrainingJobViewSet, basename="api-training-jobs")

urlpatterns = [
    path("dashboard/summary/", DashboardSummaryAPIView.as_view(), name="api-dashboard-summary"),
    path("forecast/now/", ForecastNowAPIView.as_view(), name="api-forecast-now"),
    path("analytics/metrics/", MetricsAPIView.as_view(), name="api-metrics"),
    path("analytics/comparison/", ComparisonAPIView.as_view(), name="api-comparison"),
    path("analytics/walk-forward/", WalkForwardAPIView.as_view(), name="api-walk-forward"),
    path("auth/token/", obtain_auth_token, name="api-token"),
    path("", include(router.urls)),
]

if settings.HAS_SPECTACULAR:
    from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

    urlpatterns += [
        path("schema/", SpectacularAPIView.as_view(), name="api-schema"),
        path(
            "docs/",
            SpectacularSwaggerView.as_view(url_name="api-schema"),
            name="api-docs",
        ),
    ]
