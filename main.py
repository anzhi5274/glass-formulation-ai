"""求解器演示入口：用一条假废液组成调用 GlassFormulationSolver 并打印结果。

假废液组成（wt%，合计 100）：Na2O 80 / SO3 5 / Al2O3 15。
直接运行：python main.py
"""

from __future__ import annotations

import sys

from src.solver import GlassFormulationSolver

# 假的碱洗中放废液组成：Na2O 80 wt%, SO3 5 wt%, Al2O3 15 wt%
FAKE_WASTE_COMPOSITION: dict[str, float] = {
    "Na2O": 80.0,
    "SO3": 5.0,
    "Al2O3": 15.0,
}


def format_composition(composition: dict[str, float]) -> str:
    """把 {组分: wt%} 渲染成一行便于阅读的文本。"""
    return ", ".join(
        f"{component} {value:g}" for component, value in composition.items()
    )


def main() -> int:
    # 控制台编码兜底：管道/重定向时也按 UTF-8 输出中文
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # 1) 实例化求解器（基础玻璃使用 solver 内置的占位组成）
    solver = GlassFormulationSolver(waste_composition=FAKE_WASTE_COMPOSITION)

    # 2) 调用 solve()：L 从 0.15 扫描到 0.35
    result = solver.solve()

    # 3) 打印扫描明细（逐点 Na2O <= 23% 与 SO3 阈值判定，含免责声明）
    print(result.to_text())
    print()

    # 4) 打印最终推荐包容量 L 与对应的玻璃配方组成
    best = result.best_point
    if best is None:
        print("推荐包容量 L = 无可行解（0.15 - 0.35 全部超限）。", flush=True)
        return 1

    print(
        f"推荐包容量 L = {best.waste_loading:.2f} "
        f"（{best.waste_loading * 100:.0f} wt%）"
    )
    print(
        f"基础玻璃/添加剂组成 (wt%): "
        f"{format_composition(result.additive_composition)}"
    )
    print(f"推荐最终玻璃组成 (wt%): {format_composition(best.final_glass_composition)}")
    for constraint in best.constraints:
        print(
            f"  {constraint.name}: {constraint.value_wt_pct:.2f} wt% / "
            f"上限 {constraint.limit_wt_pct:.2f} wt% / "
            f"裕度 {constraint.margin_wt_pct:+.2f} wt%"
        )
    print(f"限制性因素排序: {' > '.join(result.limiting_factors)}")
    print(f"不确定性标记: {result.uncertainty_flag}")
    print(f"声明: {result.disclaimer}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


