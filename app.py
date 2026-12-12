"""Streamlit 交互界面：输入废液氧化物组成，调用 GlassFormulationSolver 推算配方。

运行方式：streamlit run app.py

对应 AGENT_GUIDE.md：
    * 阈值由 src.solver 从 rules.yaml 读取，界面不写死任何阈值；
    * 侧边栏输入框的氧化物清单从 seed_recipes.yaml 动态提取；
    * 结果页展示 uncertainty_flag 与阈值来源（硬性规则 1）；
    * 结果页转引 dataset_info.disclaimer（硬性规则 5）。
"""

from __future__ import annotations

import math

import streamlit as st
import yaml

from src.models import (
    COMPOSITION_SUM_TOLERANCE_WT_PCT,
    RECIPES_PATH,
    TARGET_COMPOSITION_SUM_WT_PCT,
)
from src.solver import GlassFormulationSolver, ScanPoint, SolverResult

# 侧边栏提示用的示例组成（wt%，合计 100）；仅作提示，不作为默认值
EXAMPLE_WASTE_COMPOSITION: dict[str, float] = {
    "Na2O": 80.0,
    "SO3": 5.0,
    "Al2O3": 15.0,
}

# 从 seed_recipes.yaml 中收集氧化物键名的字段
COMPOSITION_FIELDS: tuple[str, ...] = (
    "waste_oxide_composition",
    "additive_composition",
)


def load_oxide_components() -> list[str]:
    """从 seed_recipes.yaml 提取废物/添加剂组成中出现过的全部氧化物键名。

    按首次出现顺序去重，作为侧边栏输入框的动态清单。
    """
    if not RECIPES_PATH.is_file():
        raise FileNotFoundError(f"未找到配方知识库 YAML：{RECIPES_PATH}")

    document = yaml.safe_load(RECIPES_PATH.read_text(encoding="utf-8"))
    records = document.get("records") if isinstance(document, dict) else None
    if not isinstance(records, list):
        raise ValueError(f"{RECIPES_PATH.name} 缺少 records 列表")

    components: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        for field_name in COMPOSITION_FIELDS:
            composition = record.get(field_name) or {}
            if not isinstance(composition, dict):
                continue
            for component in composition:
                name = str(component).strip()
                if name and name not in components:
                    components.append(name)

    if not components:
        raise ValueError(f"{RECIPES_PATH.name} 未提供任何氧化物组成键名")
    return components


# ---------------------------------------------------------------------------
# 展示层辅助函数
# ---------------------------------------------------------------------------
def composition_total(composition: dict[str, float]) -> float:
    """组成合计（wt%），用 fsum 避免浮点累加抖动。"""
    return math.fsum(composition.values())


def composition_rows(composition: dict[str, float]) -> list[dict[str, object]]:
    """把 {组分: wt%} 转成 st.dataframe 可直接渲染的行列表。"""
    return [
        {"氧化物": component, "含量 (wt%)": round(value, 3)}
        for component, value in composition.items()
    ]


def constraint_rows(point: ScanPoint) -> list[dict[str, object]]:
    """按裕度从紧到松排列约束明细（裕度为负即超限）。"""
    ordered = sorted(point.constraints, key=lambda item: item.margin_wt_pct)
    return [
        {
            "约束": item.name,
            "当前值 (wt%)": round(item.value_wt_pct, 3),
            "上限 (wt%)": round(item.limit_wt_pct, 3),
            "裕度 (wt%)": round(item.margin_wt_pct, 3),
            "判定": "通过" if item.passed else "超限",
        }
        for item in ordered
    ]


def scan_rows(result: SolverResult) -> list[dict[str, object]]:
    """逐包容量采样点的判定明细（列按 rules.yaml 中的约束动态生成）。"""
    constraint_names = (
        [item.name for item in result.scan_points[0].constraints]
        if result.scan_points
        else []
    )
    rows: list[dict[str, object]] = []
    for point in result.scan_points:
        row: dict[str, object] = {"L": round(point.waste_loading, 2)}
        for name in constraint_names:
            item = point.constraint(name)
            row[f"{name} (wt%)"] = round(item.value_wt_pct, 3)
            row[f"{name} 上限 (wt%)"] = round(item.limit_wt_pct, 3)
        row["判定"] = "可行" if point.passed else "不可行"
        row["限制性因素"] = point.limiting_constraint.name
        rows.append(row)
    return rows


def threshold_rows(result: SolverResult) -> list[dict[str, object]]:
    """阈值规则来源表：硬性规则 1 要求数值可溯源并带不确定性标记。"""
    return [
        {
            "约束": rule.name,
            "基准上限 (wt%)": rule.max_limit_wt_pct,
            "随包容量联动": "是" if rule.depends_on_loading else "否",
            "包容量锚点": "，".join(
                f"L={loading:.2f} → {value:g} wt%"
                for loading, value in rule.loading_limit_points
            )
            or "—",
            "锚点": rule.anchor_id or "—",
            "不确定性标记": rule.uncertainty_flag,
            "来源": rule.source_citation,
        }
        for rule in result.constraint_rules
    ]


def format_optional(value: float | None, unit: str) -> str:
    """占位性能量级：无可行解时为 None，用破折号占位。"""
    return "—" if value is None else f"{value:g} {unit}"


def json_summary(result: SolverResult) -> dict[str, object]:
    """完整结果的 JSON 视图（st.json 用）。"""
    best = result.best_point
    reference = best or (result.scan_points[0] if result.scan_points else None)
    return {
        "waste_composition_wt_pct": result.waste_composition,
        "additive_composition_wt_pct": result.additive_composition,
        "scan_range": [result.waste_loading_min, result.waste_loading_max],
        "max_waste_loading": result.max_waste_loading,
        "final_glass_composition_wt_pct": (
            None if best is None else best.final_glass_composition
        ),
        "limiting_factors": list(result.limiting_factors),
        "constraints": [] if reference is None else constraint_rows(reference),
        "constraint_rules": [
            {
                "name": rule.name,
                "max_limit_wt_pct": rule.max_limit_wt_pct,
                "depends_on_loading": rule.depends_on_loading,
                "loading_limit_points": [
                    {"waste_loading": loading, "limit_wt_pct": value}
                    for loading, value in rule.loading_limit_points
                ],
                "source_citation": rule.source_citation,
                "uncertainty_flag": rule.uncertainty_flag,
            }
            for rule in result.constraint_rules
        ],
        "uncertainty_flag": result.uncertainty_flag,
        "disclaimer": result.disclaimer,
    }


# ---------------------------------------------------------------------------
# 求解与结果渲染
# ---------------------------------------------------------------------------
def solve_waste_composition(waste_composition: dict[str, float]) -> SolverResult:
    """实例化求解器（阈值来自 rules.yaml）并完成包容量扫描。"""
    solver = GlassFormulationSolver(waste_composition=waste_composition)
    return solver.solve()


def render_result(result: SolverResult) -> None:
    """渲染推荐包容量、最终玻璃组成、限制性因素与声明。"""
    st.divider()
    st.subheader("推算结果")
    st.caption(
        "本次输入组成 (wt%)："
        + "，".join(
            f"{component} {value:g}"
            for component, value in result.waste_composition.items()
        )
        + f"；扫描区间 L = {result.waste_loading_min:.2f} - "
        f"{result.waste_loading_max:.2f}，步长 {result.waste_loading_step:.2f}"
    )

    best = result.best_point
    if best is None:
        st.error(
            "扫描区间内无可行解：全部包容量采样点均超限，"
            "需调整基础玻璃（添加剂）组成或扩大扫描区间。"
        )
    else:
        st.success(
            f"推荐包容量：L = {best.waste_loading:.2f}"
            f"（{best.waste_loading * 100:.0f} wt%）"
        )

    reference = best or (result.scan_points[0] if result.scan_points else None)

    left, right = st.columns(2)
    with left:
        st.markdown("#### 最终玻璃组成")
        if best is None:
            st.info("无可行解，不输出推荐的最终玻璃组成。")
        else:
            st.dataframe(
                composition_rows(best.final_glass_composition),
                hide_index=True,
            )
    with right:
        st.markdown("#### 限制性因素")
        if reference is None:
            st.info("没有可用的包容量采样点。")
        else:
            st.write("按裕度从紧到松：" + " > ".join(result.limiting_factors))
            st.dataframe(constraint_rows(reference), hide_index=True)

    metric_columns = st.columns(3)
    metric_columns[0].metric("不确定性标记", result.uncertainty_flag)
    metric_columns[1].metric(
        "1150 °C 黏度（占位）",
        format_optional(result.viscosity_1150c_pa_s, "Pa·s"),
    )
    metric_columns[2].metric(
        "1150 °C 电导率（占位）",
        format_optional(result.conductivity_1150c_s_per_m, "S/m"),
    )

    with st.expander("包容量扫描明细"):
        st.dataframe(scan_rows(result), hide_index=True)

    with st.expander("约束阈值规则（来源与不确定性）"):
        st.dataframe(threshold_rows(result), hide_index=True)

    with st.expander("完整结果（JSON）"):
        st.json(json_summary(result))

    st.caption(f"声明：{result.disclaimer}")


# ---------------------------------------------------------------------------
# 页面主入口
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(
        page_title="碱洗中放废液玻璃固化配方推算",
        page_icon="🧪",
        layout="wide",
    )
    st.title("碱洗中放废液玻璃固化配方推算")
    st.caption("输入废液的氧化物组成（wt%），扫描包容量可行域并给出推荐配方。")

    try:
        oxide_components = load_oxide_components()
    except (OSError, ValueError, yaml.YAMLError) as error:
        st.error(f"读取 {RECIPES_PATH.name} 失败：{error}")
        return

    with st.sidebar:
        st.header("废液氧化物组成")
        st.caption(
            f"共 {len(oxide_components)} 个氧化物组分"
            f"（来自 {RECIPES_PATH.name}），单位 wt%，"
            "合计需为 100 ± 0.1 wt%。"
        )
        st.caption(
            "示例："
            + "，".join(
                f"{component} {value:g}"
                for component, value in EXAMPLE_WASTE_COMPOSITION.items()
            )
            + "（合计 100 wt%）"
        )

        waste_composition: dict[str, float] = {}
        for component in oxide_components:
            waste_composition[component] = st.number_input(
                f"{component} (wt%)",
                min_value=0.0,
                max_value=100.0,
                value=0.0,
                step=0.1,
                format="%.2f",
                key=f"waste_component_{component}",
            )

        total = composition_total(waste_composition)
        filled = sum(1 for value in waste_composition.values() if value > 0.0)
        st.metric("组成合计 (wt%)", f"{total:.2f}")
        st.caption(f"已填写组分：{filled} / {len(oxide_components)}")
        if (
            abs(total - TARGET_COMPOSITION_SUM_WT_PCT)
            > COMPOSITION_SUM_TOLERANCE_WT_PCT
        ):
            st.warning(
                f"组成合计需归一为 {TARGET_COMPOSITION_SUM_WT_PCT:g} ± "
                f"{COMPOSITION_SUM_TOLERANCE_WT_PCT:g} wt%"
                f"（当前 {total:.2f} wt%，"
                f"相差 {total - TARGET_COMPOSITION_SUM_WT_PCT:+.2f} wt%），"
                "否则求解器会拒绝本次输入。"
            )

        run_clicked = st.button("开始推算配方", type="primary")

    if run_clicked:
        try:
            result = solve_waste_composition(waste_composition)
        except (ValueError, FileNotFoundError) as error:
            st.session_state.pop("solver_result", None)
            st.error(f"推算失败：{error}")
        else:
            # 结果放入 session_state：页面重跑后仍保留上一次推算结果
            st.session_state["solver_result"] = result

    result = st.session_state.get("solver_result")
    if result is None:
        st.info("请在左侧填写废液氧化物组成，然后点击“开始推算配方”。")
        return

    render_result(result)


if __name__ == "__main__":
    main()
