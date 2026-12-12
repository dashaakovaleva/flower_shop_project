"""Построение интерактивных графиков Plotly для HTML-интерфейса."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

PINK = "#c2577a"          # основной розовый
BERRY = "#8a3f5a"         # глубокий ягодный
ROSE = "#c2577a"          # акцентный розовый
GOLD = "#c9922f"          # тёплый янтарный
YELLOW = "#c99a24"        # золотисто-жёлтый — контраст к розовому
BLUE = "#5b7fa6"          # пыльный синий
PLUM = "#6d4c5c"          # сливовый для фактических рядов
INK = "#5a3f49"
MUTED = "#8a7370"
GRID = "#f2e2d9"

PLOT_CONFIG = {
    "displayModeBar": False,
    "responsive": True,
    "scrollZoom": False,
}


def _base_layout(title: str = "", height: int = 340) -> dict:
    return {
        "title": {
            "text": title,
            "font": {"size": 15, "color": INK, "family": "Segoe UI, sans-serif"},
            "x": 0.01,
        },
        "height": height,
        "margin": {"l": 42, "r": 18, "t": 54 if title else 18, "b": 38},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": "Segoe UI, sans-serif", "color": MUTED, "size": 12},
        "xaxis": {"gridcolor": GRID, "zeroline": False, "showline": False},
        "yaxis": {"gridcolor": GRID, "zeroline": False, "showline": False},
        "hovermode": "x unified",
        "legend": {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "right",
            "x": 1,
            "font": {"size": 11},
        },
    }


def _html(figure: go.Figure, div_id: str) -> str:
    return pio.to_html(
        figure,
        include_plotlyjs=False,
        full_html=False,
        div_id=div_id,
        config=PLOT_CONFIG,
    )


def revenue_chart(frame: pd.DataFrame, title: str = "Выручка по дням") -> str:
    if frame.empty:
        return ""
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=frame["date"],
            y=frame["revenue"],
            mode="lines",
            name="Выручка",
            line={"color": PINK, "width": 2.4},
            fill="tozeroy",
            fillcolor="rgba(194,106,134,0.12)",
            hovertemplate="%{x|%d.%m.%Y}<br>%{y:,.0f} ₽<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(title))
    figure.update_yaxes(tickformat=",.0f", ticksuffix=" ₽")
    return _html(figure, "chart-revenue")


def forecast_chart(
    history: pd.DataFrame,
    forecast: pd.DataFrame,
    *,
    product_label: str = "Все товары",
) -> str:
    figure = go.Figure()
    if not history.empty:
        figure.add_trace(
            go.Scatter(
                x=history["date"],
                y=history["quantity"],
                mode="lines",
                name="История",
                line={"color": PLUM, "width": 2.0},
                hovertemplate="%{x|%d.%m.%Y}<br>факт: %{y:.0f}<extra></extra>",
            )
        )

    if not forecast.empty:
        figure.add_trace(
            go.Scatter(
                x=forecast["date"],
                y=forecast["upper"],
                mode="lines",
                line={"width": 0},
                showlegend=False,
                hoverinfo="skip",
            )
        )
        figure.add_trace(
            go.Scatter(
                x=forecast["date"],
                y=forecast["lower"],
                mode="lines",
                line={"width": 0},
                fill="tonexty",
                fillcolor="rgba(194,87,122,0.16)",
                name="80% интервал",
                hoverinfo="skip",
            )
        )
        figure.add_trace(
            go.Scatter(
                x=forecast["date"],
                y=forecast["predicted"],
                mode="lines+markers",
                name="Прогноз",
                line={"color": ROSE, "width": 2.6, "dash": "dash"},
                marker={"size": 7, "color": ROSE},
                hovertemplate="%{x|%d.%m.%Y}<br>прогноз: %{y:.1f}<extra></extra>",
            )
        )
        peaks = forecast[forecast["is_peak"].astype(bool)]
        if not peaks.empty:
            figure.add_trace(
                go.Scatter(
                    x=peaks["date"],
                    y=peaks["predicted"],
                    mode="markers+text",
                    name="Пиковая дата",
                    marker={"size": 12, "color": GOLD, "symbol": "star"},
                    text=peaks["holiday_name"].fillna("").str[:18],
                    textposition="top center",
                    textfont={"size": 10, "color": GOLD},
                    hovertemplate="%{x|%d.%m.%Y}<br>%{text}<extra></extra>",
                )
            )

    figure.update_layout(**_base_layout(f"Прогноз спроса: {product_label}", height=390))
    figure.update_yaxes(title_text="Количество, шт.")
    return _html(figure, "chart-forecast")


def backtest_chart(frame: pd.DataFrame, title: str = "Факт и прогноз на отложенном году") -> str:
    if frame.empty:
        return ""
    daily = (
        frame.groupby("date", as_index=False)
        .agg(actual=("actual", "sum"), predicted=("predicted", "sum"))
        .sort_values("date")
    )
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=daily["date"],
            y=daily["actual"],
            mode="lines",
            name="Факт",
            line={"color": PLUM, "width": 2.2},
            hovertemplate="%{x|%d.%m.%Y}<br>факт: %{y:.0f}<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=daily["date"],
            y=daily["predicted"],
            mode="lines",
            name="Прогноз",
            line={"color": YELLOW, "width": 2.2, "dash": "dash"},
            hovertemplate="%{x|%d.%m.%Y}<br>прогноз: %{y:.0f}<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(title, height=390))
    figure.update_yaxes(title_text="Суммарные продажи, шт.")
    return _html(figure, "chart-backtest")


def weekly_comparison_chart(stats: dict) -> str:
    if not stats.get("available"):
        return ""
    days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    synthetic = [stats["weekly_synthetic"].get(str(i), stats["weekly_synthetic"].get(i, 0)) for i in range(7)]
    real = [stats["weekly_real"].get(str(i), stats["weekly_real"].get(i, 0)) for i in range(7)]
    figure = go.Figure(
        data=[
            go.Bar(name="Синтетика (2 года)", x=days, y=synthetic, marker_color=ROSE),
            go.Bar(name="Реальный датасет", x=days, y=real, marker_color=YELLOW),
        ]
    )
    figure.update_layout(**_base_layout("Недельный профиль спроса (нормированный)", height=340))
    figure.update_layout(barmode="group")
    figure.update_yaxes(title_text="Доля от среднего")
    return _html(figure, "chart-weekly-comparison")


def monthly_comparison_chart(stats: dict) -> str:
    if not stats.get("available"):
        return ""
    months = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]
    synthetic = [
        stats["monthly_synthetic"].get(str(i), stats["monthly_synthetic"].get(i, 0))
        for i in range(1, 13)
    ]
    real = [
        stats["monthly_real"].get(str(i), stats["monthly_real"].get(i, 0))
        for i in range(1, 13)
    ]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=months,
            y=synthetic,
            mode="lines+markers",
            name="Синтетика",
            line={"color": ROSE, "width": 2.4},
        )
    )
    figure.add_trace(
        go.Scatter(
            x=months,
            y=real,
            mode="lines+markers",
            name="Реальный датасет",
            line={"color": YELLOW, "width": 2.4},
        )
    )
    figure.update_layout(**_base_layout("Месячный профиль спроса (нормированный)", height=340))
    figure.update_yaxes(title_text="Доля от среднего")
    return _html(figure, "chart-monthly-comparison")


def threshold_cost_chart(analysis: dict) -> str:
    if not analysis.get("available") or not analysis.get("points"):
        return ""
    points = analysis["points"]
    multipliers = [item["multiplier"] for item in points]
    costs = [item["cost_per_observation"] for item in points]
    recalls = [item["recall"] for item in points]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=multipliers,
            y=costs,
            mode="lines",
            name="Потери на наблюдение",
            line={"color": ROSE, "width": 2.4},
            hovertemplate="Порог ×%{x:.2f}<br>потери: %{y:.3f}<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=multipliers,
            y=recalls,
            mode="lines",
            name="Recall, %",
            yaxis="y2",
            line={"color": YELLOW, "width": 2.0, "dash": "dot"},
            hovertemplate="Порог ×%{x:.2f}<br>recall: %{y:.1f}%<extra></extra>",
        )
    )
    optimal = analysis.get("optimal")
    if optimal:
        figure.add_vline(
            x=optimal["multiplier"],
            line_dash="dash",
            line_color=INK,
            annotation_text="оптимум",
            annotation_position="top right",
        )
    figure.update_layout(**_base_layout("Порог тревоги и стоимость ошибок", height=340))
    figure.update_layout(
        yaxis={"title": "Потери на наблюдение", "gridcolor": GRID},
        yaxis2={
            "title": "Recall, %",
            "overlaying": "y",
            "side": "right",
            "range": [0, 100],
            "showgrid": False,
        },
        xaxis={"title": "Множитель к 80-му перцентилю", "gridcolor": GRID},
    )
    return _html(figure, "chart-threshold-cost")


def metrics_comparison_chart(metrics: list[dict]) -> str:
    normal = next((m for m in metrics if m["segment"] == "normal"), None)
    peak = next((m for m in metrics if m["segment"] == "peak"), None)
    labels = ["MAE", "RMSE", "MAPE, %"]
    normal_values = [normal["mae"], normal["rmse"], normal["mape"]] if normal else [0, 0, 0]
    peak_values = [peak["mae"], peak["rmse"], peak["mape"]] if peak else [0, 0, 0]
    figure = go.Figure(
        data=[
            go.Bar(name="Обычные дни", x=labels, y=normal_values, marker_color=YELLOW),
            go.Bar(name="Пиковые дни", x=labels, y=peak_values, marker_color=ROSE),
        ]
    )
    figure.update_layout(**_base_layout("Ошибки на обычных и пиковых днях", height=320))
    figure.update_layout(barmode="group")
    return _html(figure, "chart-metrics")


def top_products_chart(frame: pd.DataFrame, title: str = "Топ товаров по выручке") -> str:
    if frame.empty:
        return ""
    data = frame.sort_values("revenue", ascending=True).tail(8)
    figure = go.Figure(
        go.Bar(
            x=data["revenue"],
            y=data["product__name"],
            orientation="h",
            marker_color=PINK,
            hovertemplate="%{y}<br>%{x:,.0f} ₽<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(title, height=340))
    figure.update_xaxes(tickformat=",.0f", ticksuffix=" ₽")
    return _html(figure, "chart-top-products")


def demand_error_histogram(frame: pd.DataFrame) -> str:
    if frame.empty:
        return ""
    errors = (frame["predicted"] - frame["actual"]).to_numpy()
    figure = go.Figure(
        go.Histogram(
            x=errors,
            nbinsx=40,
            marker_color=ROSE,
            opacity=0.8,
            hovertemplate="Ошибка: %{x:.1f}<br>Частота: %{y}<extra></extra>",
        )
    )
    figure.add_vline(x=0, line_dash="dash", line_color=YELLOW)
    figure.update_layout(**_base_layout("Распределение ошибки прогноза (прогноз − факт)", height=320))
    figure.update_xaxes(title_text="Ошибка, шт.")
    figure.update_yaxes(title_text="Количество наблюдений")
    return _html(figure, "chart-error-histogram")
