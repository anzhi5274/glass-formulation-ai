"""包容量扫描求解器（阈值来自 rules.yaml 的工程化版本）。

对应 AGENT_GUIDE.md：
    * 硬性规则 1：结果携带 uncertainty_flag，约束规则自带 source_citation；
    * 硬性规则 2：H2（SO3 包容量联动）的阈值在包容量循环内部、用当前玻璃组成
      与当前包容量重新求值，禁止循环外快照；
    * 硬性规则 3：黏度/电导率占位性能函数签名固定，函数体内标注
      ``# TODO: replace with calibrated model``；
    * 硬性规则 5：输出必须携带 dataset_info.disclaimer。

本文件不保存任何阈值数值：Na2O 上限与 SO3 上限全部从根目录 ``rules.yaml``
的 ``constraints`` 读取，规则文件缺失或字段不全时直接报错。扫描区间与基础玻璃
占位组成是需求方给定的“占位参数”，不是文献阈值。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from src.models import (
    COMPOSITION_SUM_TOLERANCE_WT_PCT,
    TARGET_COMPOSITION_SUM_WT_PCT,
    Composition,
    RECIPES_PATH,
    REPO_ROOT,
)

# 需求方给定的扫描区间（占位参数，非文献阈值）
SCAN_LOADING_MIN: float = 0.15
SCAN_LOADING_MAX: float = 0.35
SCAN_LOADING_STEP: float = 0.01

# 需求方给定的基础玻璃占位组成（wt%，合计 100）
PLACEHOLDER_ADDITIVE_COMPOSITION: Composition = {
    "SiO2": 55.0,
    "B2O3": 15.0,
    "Na2O": 10.0,
    "Al2O3": 10.0,
    "CaO": 10.0,
}

RULES_PATH: Path = REPO_ROOT / "rules.yaml"
"""组成约束规则文件（阈值的唯一来源）。"""

LOADING_POINT_KEY_PREFIX: str = "limit_at_L_"
"""rules.yaml 中按包容量给出的阈值锚点键名前缀，如 ``limit_at_L_0_2``。"""

REQUIRED_CONSTRAINT_NAMES: tuple[str, ...] = ("Na2O", "SO3")
"""本求解器明细报表固定输出的约束名（阈值数值仍由 rules.yaml 提供）。"""


def _normalize_composition(field_name: str, composition: Any) -> Composition:
    """校验一组氧化物组成（wt%）：数值有限、非负、归一为 100 ± 0.1 wt%。"""
    if not isinstance(composition, dict) or not composition:
        raise ValueError(f"{field_name} 必须是非空的 {{组分: wt%}} 映射")

    normalized: Composition = {}
    for component, amount in composition.items():
        key = str(component).strip()
        if not key:
            raise ValueError(f"{field_name} 存在空组分键名")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise ValueError(f"{field_name}.{key} 必须是数值，当前为 {amount!r}")
        value = float(amount)
        if not math.isfinite(value):
            raise ValueError(f"{field_name}.{key} 必须是有限数值，当前为 {amount!r}")
        if value < 0.0:
            raise ValueError(f"{field_name}.{key} 不得为负值：{value}")
        normalized[key] = value

    total = math.fsum(normalized.values())
    if abs(total - TARGET_COMPOSITION_SUM_WT_PCT) > COMPOSITION_SUM_TOLERANCE_WT_PCT:
        raise ValueError(
            f"{field_name} 总和 {total:.3f} wt% 未归一为 "
            f"{TARGET_COMPOSITION_SUM_WT_PCT:g} ± "
            f"{COMPOSITION_SUM_TOLERANCE_WT_PCT} wt%"
        )
    return normalized


def blend_composition(
    waste_composition: Composition,
    additive_composition: Composition,
    waste_loading: float,
) -> Composition:
    """final = waste_loading * waste + (1 - waste_loading) * additive。"""
    if not 0.0 <= waste_loading <= 1.0:
        raise ValueError(f"包容量越界：{waste_loading}")
    components = sorted(set(waste_composition) | set(additive_composition))
    return {
        component: waste_loading * waste_composition.get(component, 0.0)
        + (1.0 - waste_loading) * additive_composition.get(component, 0.0)
        for component in components
    }


def _format_composition(composition: Composition) -> str:
    return ", ".join(f"{component} {value:g}" for component, value in composition.items())


# ---------------------------------------------------------------------------
# 约束规则（rules.yaml -> constraints）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ConstraintRule:
    """单条组成约束规则（来自 rules.yaml 的 ``constraints.<name>``）。

    上限按包容量求值：``depends_on_loading`` 为 False 时返回
    ``max_limit_wt_pct``；为 True 时在 ``loading_limit_points`` 之间线性插值，
    端点之外按端点值夹取（在包容量循环内部调用，禁止循环外快照）。
    """

    name: str
    max_limit_wt_pct: float
    depends_on_loading: bool = False
    loading_limit_points: tuple[tuple[float, float], ...] = ()
    applies_to: tuple[str, ...] = ()
    anchor_id: str = ""
    source_citation: str = ""
    uncertainty_flag: str = ""

    def limit_wt_pct(self, waste_loading: float) -> float:
        """求包容量 L 处的上限（wt%）。"""
        points = self.loading_limit_points
        if not points:
            return self.max_limit_wt_pct
        if waste_loading <= points[0][0]:
            return points[0][1]
        if waste_loading >= points[-1][0]:
            return points[-1][1]
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if not x0 <= waste_loading <= x1:
                continue
            if math.isclose(x1, x0):
                return y1
            ratio = (waste_loading - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
        return points[-1][1]


def _require_finite_non_negative(value: Any, field_name: str) -> float:
    """规则字段校验：必须是有限非负数值。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} 必须是数值，当前为 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field_name} 必须是有限数值，当前为 {value!r}")
    if number < 0.0:
        raise ValueError(f"{field_name} 不得为负值：{number}")
    return number


def _parse_loading_point_key(key: str) -> float:
    """把 ``limit_at_L_0_2`` 解析为包容量 L = 0.2。"""
    suffix = key[len(LOADING_POINT_KEY_PREFIX) :].replace("_", ".")
    try:
        loading = float(suffix)
    except ValueError as error:
        raise ValueError(
            f"无法从规则键名 {key!r} 解析包容量，"
            f"约定格式为 {LOADING_POINT_KEY_PREFIX}0_15（表示 L = 0.15）"
        ) from error
    if not 0.0 <= loading <= 1.0:
        raise ValueError(f"规则键名 {key!r} 解析出的包容量越界：{loading}")
    return loading


def parse_constraint_rules(document: Any) -> dict[str, ConstraintRule]:
    """把 rules.yaml 文档解析并校验为 ``{约束名: ConstraintRule}``。"""
    if not isinstance(document, dict):
        raise ValueError("rules.yaml 顶层结构必须是映射")
    constraints = document.get("constraints")
    if not isinstance(constraints, dict) or not constraints:
        raise ValueError("rules.yaml 缺少非空 constraints 映射")

    rules: dict[str, ConstraintRule] = {}
    for raw_name, spec in constraints.items():
        name = str(raw_name).strip()
        if not name:
            raise ValueError("rules.yaml 存在空约束名")
        if not isinstance(spec, dict):
            raise ValueError(f"constraints.{name} 必须是映射")
        if "max_limit" not in spec:
            raise ValueError(f"constraints.{name} 缺少 max_limit")
        max_limit = _require_finite_non_negative(
            spec["max_limit"], f"constraints.{name}.max_limit"
        )
        depends = bool(spec.get("depends_on_L", False))

        loading_points: dict[float, float] = {}
        for raw_key, value in spec.items():
            key = str(raw_key)
            if not key.startswith(LOADING_POINT_KEY_PREFIX):
                continue
            loading_points[_parse_loading_point_key(key)] = (
                _require_finite_non_negative(value, f"constraints.{name}.{key}")
            )
        if depends and not loading_points:
            raise ValueError(
                f"constraints.{name} 声明 depends_on_L 但未给出 "
                f"{LOADING_POINT_KEY_PREFIX}* 锚点"
            )
        if loading_points and not depends:
            raise ValueError(
                f"constraints.{name} 给出 {LOADING_POINT_KEY_PREFIX}* 锚点，"
                "但 depends_on_L 不为 true"
            )
        if depends:
            # max_limit 作为 L = 0 处的基准锚点（未显式给出时使用）
            loading_points.setdefault(0.0, max_limit)

        citation = " ".join(str(spec.get("source_citation", "")).split())
        if not citation:
            raise ValueError(
                f"constraints.{name} 缺少 source_citation（硬性规则 1）"
            )
        uncertainty = str(spec.get("uncertainty_flag", "")).strip()
        if not uncertainty:
            raise ValueError(
                f"constraints.{name} 缺少 uncertainty_flag（硬性规则 1）"
            )

        applies_to_raw = spec.get("applies_to") or []
        if not isinstance(applies_to_raw, list):
            raise ValueError(f"constraints.{name}.applies_to 必须是列表")

        rules[name] = ConstraintRule(
            name=name,
            max_limit_wt_pct=max_limit,
            depends_on_loading=depends,
            loading_limit_points=tuple(sorted(loading_points.items())),
            applies_to=tuple(str(item).strip() for item in applies_to_raw),
            anchor_id=str(spec.get("anchor_id", "") or "").strip(),
            source_citation=citation,
            uncertainty_flag=uncertainty,
        )
    return rules


@dataclass(frozen=True)
class ConstraintMargin:
    """单个约束在某个包容量下的取值、上限与裕度。"""

    name: str
    value_wt_pct: float
    limit_wt_pct: float

    @property
    def margin_wt_pct(self) -> float:
        """裕度 = 上限 - 当前值；负值表示超限。"""
        return self.limit_wt_pct - self.value_wt_pct

    @property
    def passed(self) -> bool:
        return self.margin_wt_pct >= 0.0


@dataclass(frozen=True)
class ScanPoint:
    """一个包容量 L 下的判定结果。"""

    waste_loading: float
    final_glass_composition: Composition
    constraints: tuple[ConstraintMargin, ...]

    @property
    def passed(self) -> bool:
        return all(constraint.passed for constraint in self.constraints)

    @property
    def violated(self) -> tuple[str, ...]:
        return tuple(
            constraint.name for constraint in self.constraints if not constraint.passed
        )

    @property
    def limiting_constraint(self) -> ConstraintMargin:
        """裕度最小（最紧）的约束。"""
        return min(self.constraints, key=lambda constraint: constraint.margin_wt_pct)

    def constraint(self, name: str) -> ConstraintMargin:
        for constraint in self.constraints:
            if constraint.name == name:
                return constraint
        raise KeyError(f"未找到约束 {name!r}")


class GlassFormulationSolver:
    """按包容量 L 扫描可行域的配方求解器（阈值来自 rules.yaml）。

    构造函数读取根目录 ``rules.yaml``（可用 ``rules_path`` 覆盖），扫描时每个
    包容量点的约束上限都在循环内部按规则重新求值。
    """

    def __init__(
        self,
        waste_composition: dict[str, float],
        additive_composition: dict[str, float] | None = None,
        *,
        waste_type: str = "MLW_ALKALINE_SCRUBBER",
        loading_min: float = SCAN_LOADING_MIN,
        loading_max: float = SCAN_LOADING_MAX,
        loading_step: float = SCAN_LOADING_STEP,
        anchors_path: str | Path | None = None,
        rules_path: str | Path | None = None,
    ) -> None:
        if not 0.0 <= loading_min <= loading_max <= 1.0:
            raise ValueError(
                f"扫描区间非法：{loading_min} - {loading_max}（要求 0 <= min <= max <= 1）"
            )
        if loading_step <= 0.0:
            raise ValueError(f"扫描步长必须为正数：{loading_step}")

        self.waste_type = waste_type
        self.waste_composition = _normalize_composition(
            "waste_composition", waste_composition
        )
        self.additive_composition = _normalize_composition(
            "additive_composition",
            PLACEHOLDER_ADDITIVE_COMPOSITION
            if additive_composition is None
            else additive_composition,
        )
        self.loading_min = float(loading_min)
        self.loading_max = float(loading_max)
        self.loading_step = float(loading_step)
        self.anchors_path = Path(anchors_path) if anchors_path is not None else RECIPES_PATH
        self.rules_path = Path(rules_path) if rules_path is not None else RULES_PATH

        # seed_recipes.yaml 只用于转引 dataset_info.disclaimer（硬性规则 5）
        self._document = self._load_document()
        # 阈值全部来自 rules.yaml，构造时一次性校验（阈值数值不在代码里写死）
        self.constraint_rules = self._load_rules()

    # -- 数据装载 ---------------------------------------------------------
    def _load_document(self) -> dict[str, Any]:
        """读取 seed_recipes.yaml（本版本仅用于转引 dataset_info.disclaimer）。"""
        if not self.anchors_path.is_file():
            raise FileNotFoundError(f"未找到配方知识库 YAML：{self.anchors_path}")
        document = yaml.safe_load(self.anchors_path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError(f"{self.anchors_path} 顶层结构必须是映射")
        return document

    @property
    def disclaimer(self) -> str:
        """硬性规则 5：对外输出必须携带的声明。"""
        info = self._document.get("dataset_info") or {}
        disclaimer = info.get("disclaimer")
        if not isinstance(disclaimer, str) or not disclaimer.strip():
            raise ValueError("seed_recipes.yaml 缺少 dataset_info.disclaimer")
        return disclaimer.strip()

    def _load_rules(self) -> dict[str, ConstraintRule]:
        """读取并校验 rules.yaml，返回 ``{约束名: 规则}``。"""
        if not self.rules_path.is_file():
            raise FileNotFoundError(f"未找到约束规则 YAML：{self.rules_path}")
        document = yaml.safe_load(self.rules_path.read_text(encoding="utf-8"))
        rules = parse_constraint_rules(document)

        missing = [name for name in REQUIRED_CONSTRAINT_NAMES if name not in rules]
        if missing:
            raise ValueError(
                f"{self.rules_path.name} 缺少本求解器报告所需约束："
                f"{', '.join(missing)}"
            )
        for rule in rules.values():
            if rule.applies_to and self.waste_type not in rule.applies_to:
                raise ValueError(
                    f"规则 {rule.name} 不适用于废物类型 {self.waste_type}"
                    f"（applies_to={list(rule.applies_to)}）"
                )
        return rules

    def constraint_rule(self, name: str) -> ConstraintRule:
        """按约束名取规则，缺失时抛出 KeyError。"""
        try:
            return self.constraint_rules[name]
        except KeyError as error:
            raise KeyError(f"rules.yaml 未定义约束 {name!r}") from error

    # -- 阈值函数（循环内求值） -------------------------------------------
    def constraint_limit_wt_pct(
        self,
        name: str,
        final_glass: Composition,
        waste_loading: float,
    ) -> float:
        """在包容量循环内部求某个约束的上限（硬性规则 2：禁止循环外快照）。

        上限本身来自 rules.yaml：常数型约束返回 ``max_limit``；声明
        ``depends_on_L`` 的约束按 ``limit_at_L_*`` 锚点随包容量重新求值。
        """
        if not final_glass:
            raise ValueError(f"{name} 阈值求值需要当前玻璃组成")
        return self.constraint_rule(name).limit_wt_pct(waste_loading)

    def na2o_upper_limit_wt_pct(
        self, final_glass: Composition, waste_loading: float = 0.0
    ) -> float:
        """H1：Na2O 上限（取自 rules.yaml ``constraints.Na2O``）。"""
        return self.constraint_limit_wt_pct("Na2O", final_glass, waste_loading)

    def so3_solubility_limit_wt_pct(
        self, final_glass: Composition, waste_loading: float = 0.0
    ) -> float:
        """H2：SO3 溶解度上限（取自 rules.yaml，随包容量 L 联动）。

        AGENT_GUIDE.md 硬性规则 2 要求该上限在包容量循环内部、用当前玻璃组成
        重新求值，因此本函数接收“当前玻璃组成 + 当前包容量”；当前占位实现只
        实现了包容量联动（``limit_at_L_*`` 锚点线性插值），尚未引入玻璃组成项，
        循环外快照仍会把高包容量配方误判为可行。

        # TODO: replace with calibrated model
        """
        return self.constraint_limit_wt_pct("SO3", final_glass, waste_loading)

    # -- 占位性能函数（签名固定，硬性规则 3） ------------------------------
    def estimate_viscosity_1150c_pa_s(self, final_glass: Composition) -> float:
        """1150 °C 黏度占位函数：仅作量级自检，不得作为优化约束。

        # TODO: replace with calibrated model
        """
        sio2 = final_glass.get("SiO2", 0.0)
        na2o = final_glass.get("Na2O", 0.0)
        return round(2.0 + 0.15 * sio2 - 0.20 * na2o, 3)

    def estimate_conductivity_1150c_s_per_m(self, final_glass: Composition) -> float:
        """1150 °C 电导率占位函数：仅作量级自检，不得作为优化约束。

        # TODO: replace with calibrated model
        """
        na2o = final_glass.get("Na2O", 0.0)
        return round(0.6 * na2o + 10.0, 3)

    # -- 扫描与求解 -------------------------------------------------------
    def loading_grid(self) -> list[float]:
        """包容量采样网格（含两端点，按步长取整避免浮点抖动）。"""
        count = int(round((self.loading_max - self.loading_min) / self.loading_step))
        grid = [self.loading_min + index * self.loading_step for index in range(count + 1)]
        if grid[-1] < self.loading_max - 1e-9:
            grid.append(self.loading_max)
        return [round(max(0.0, min(1.0, value)), 10) for value in grid]

    def evaluate(self, waste_loading: float) -> ScanPoint:
        """在单个包容量下求最终玻璃组成，并在循环内部按规则求各约束上限。"""
        final_glass = blend_composition(
            self.waste_composition, self.additive_composition, waste_loading
        )
        constraints = tuple(
            ConstraintMargin(
                name=rule.name,
                value_wt_pct=final_glass.get(rule.name, 0.0),
                limit_wt_pct=self.constraint_limit_wt_pct(
                    rule.name, final_glass, waste_loading
                ),
            )
            for rule in self.constraint_rules.values()
        )
        return ScanPoint(
            waste_loading=round(float(waste_loading), 10),
            final_glass_composition=final_glass,
            constraints=constraints,
        )

    def solve(self) -> SolverResult:
        """扫描全部包容量点，返回最大可行包容量及限制性因素排序。"""
        scan_points = tuple(self.evaluate(loading) for loading in self.loading_grid())
        best = max(
            (point for point in scan_points if point.passed),
            key=lambda point: point.waste_loading,
            default=None,
        )
        result = SolverResult(
            waste_composition=dict(self.waste_composition),
            additive_composition=dict(self.additive_composition),
            waste_loading_min=self.loading_min,
            waste_loading_max=self.loading_max,
            waste_loading_step=self.loading_step,
            scan_points=scan_points,
            uncertainty_flag="ENGINEERING_ESTIMATE",
            disclaimer=self.disclaimer,
            constraint_rules=tuple(self.constraint_rules.values()),
            viscosity_1150c_pa_s=(
                self.estimate_viscosity_1150c_pa_s(best.final_glass_composition)
                if best is not None
                else None
            ),
            conductivity_1150c_s_per_m=(
                self.estimate_conductivity_1150c_s_per_m(best.final_glass_composition)
                if best is not None
                else None
            ),
        )
        return result


@dataclass(frozen=True)
class SolverResult:
    """扫描结果：全部采样点 + 最佳可行解 + 约束规则 + 占位性能量级。"""

    waste_composition: Composition
    additive_composition: Composition
    waste_loading_min: float
    waste_loading_max: float
    waste_loading_step: float
    scan_points: tuple[ScanPoint, ...]
    uncertainty_flag: str
    disclaimer: str
    constraint_rules: tuple[ConstraintRule, ...] = ()
    viscosity_1150c_pa_s: float | None = None
    conductivity_1150c_s_per_m: float | None = None

    @property
    def feasible_points(self) -> tuple[ScanPoint, ...]:
        return tuple(point for point in self.scan_points if point.passed)

    @property
    def best_point(self) -> ScanPoint | None:
        """可行点中包容量最大的一个；无可行解时返回 None。"""
        feasible = self.feasible_points
        if not feasible:
            return None
        return max(feasible, key=lambda point: point.waste_loading)

    @property
    def max_waste_loading(self) -> float | None:
        best = self.best_point
        return None if best is None else best.waste_loading

    @property
    def limiting_factors(self) -> tuple[str, ...]:
        """按裕度从紧到松排序的限制性因素（有可行解时以最佳点为准）。"""
        reference = self.best_point or (self.scan_points[0] if self.scan_points else None)
        if reference is None:
            return ()
        return tuple(
            constraint.name
            for constraint in sorted(
                reference.constraints, key=lambda constraint: constraint.margin_wt_pct
            )
        )

    def to_text(self) -> str:
        """渲染为可直接打印的多行文本（含免责声明，硬性规则 5）。"""
        lines: list[str] = []
        lines.append("=" * 78)
        lines.append("玻璃固化配方包容量扫描（阈值来自 rules.yaml）")
        lines.append("=" * 78)
        lines.append(
            f"扫描区间: L = {self.waste_loading_min:.2f} - "
            f"{self.waste_loading_max:.2f}, 步长 {self.waste_loading_step:.2f}"
        )
        lines.append(f"废物组成 (wt%): {_format_composition(self.waste_composition)}")
        lines.append(
            f"基础玻璃占位组成 (wt%): {_format_composition(self.additive_composition)}"
        )
        lines.append("约束规则来源: rules.yaml")
        for rule in self.constraint_rules:
            if rule.depends_on_loading:
                points = "，".join(
                    f"L={loading:.2f} → {value:g} wt%"
                    for loading, value in rule.loading_limit_points
                )
                lines.append(f"  - {rule.name}: 联动上限 {points}")
            else:
                lines.append(
                    f"  - {rule.name}: 常数上限 {rule.max_limit_wt_pct:g} wt%"
                )
            lines.append(f"    来源: {rule.source_citation}")
        lines.append("-" * 78)
        lines.append(
            f"{'L':>5} {'Na2O':>7} {'Na2O上限':>9} {'SO3':>6} {'SO3上限':>8} "
            f"{'判定':>6}  限制性因素"
        )
        for point in self.scan_points:
            na2o = point.constraint("Na2O")
            so3 = point.constraint("SO3")
            verdict = "可行" if point.passed else "不可行"
            lines.append(
                f"{point.waste_loading:>5.2f} {na2o.value_wt_pct:>7.2f} "
                f"{na2o.limit_wt_pct:>9.2f} {so3.value_wt_pct:>6.2f} "
                f"{so3.limit_wt_pct:>8.2f} {verdict:>6}  "
                f"{point.limiting_constraint.name}"
            )
        lines.append("-" * 78)

        best = self.best_point
        if best is None:
            lines.append("结论: 扫描区间内无可行解，需调整添加剂组成或扩大扫描区间。")
        else:
            lines.append(
                f"结论: 最大可行包容量 L = {best.waste_loading:.2f} "
                f"({best.waste_loading * 100:.0f} wt%)"
            )
            for constraint in best.constraints:
                status = "通过" if constraint.passed else "超限"
                lines.append(
                    f"  - {constraint.name}: {constraint.value_wt_pct:.2f} wt%, "
                    f"上限 {constraint.limit_wt_pct:.2f} wt%, "
                    f"裕度 {constraint.margin_wt_pct:+.2f} wt% [{status}]"
                )
            lines.append(
                "  推荐最终玻璃组成 (wt%): "
                + _format_composition(best.final_glass_composition)
            )
            lines.append("  限制性因素排序: " + " > ".join(self.limiting_factors))
            lines.append(
                "  占位性能量级自检（非约束）: "
                f"黏度 {self.viscosity_1150c_pa_s} Pa.s, "
                f"电导率 {self.conductivity_1150c_s_per_m} S/m"
            )
        lines.append(f"不确定性标记: {self.uncertainty_flag}")
        lines.append(f"声明: {self.disclaimer}")
        lines.append("=" * 78)
        return "\n".join(lines)

