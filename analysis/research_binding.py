"""Reviewed thermodynamic cycles and Boresch restraint standard-state correction."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import math
from pathlib import Path

from scipy.integrate import quad

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle

from .research_reweighting import R


AVOGADRO = 6.02214076e23


def boresch_attach_kj_mol(temperature, concentration, distance, angles_deg, force_constants):
    """Free energy of attaching six independent restraints to a decoupled ligand.

    Integrate the radial and angular Jacobian explicitly. Angular force constants
    multiply radians squared and each energy term includes the factor 1/2.
    """
    rt = R * temperature
    sigmas = [math.sqrt(rt / k) for k in force_constants]

    def radial(z):
        return (distance + sigmas[0] * z)**2 * math.exp(-z*z/2)

    r_int = sigmas[0] * quad(radial, max(-12, -distance / sigmas[0]), 12, epsabs=0, epsrel=1e-10)[0]
    a_int = []
    for angle_deg, sigma in zip(angles_deg, sigmas[1:3]):
        angle = math.radians(angle_deg)
        if not 0 < angle < math.pi:
            raise ValidationError("两个 Boresch 夹角须严格介于 0° 和 180°。")
        low, high = max(-12, -angle / sigma), min(12, (math.pi - angle) / sigma)
        integral = quad(lambda z: math.sin(angle + sigma*z) * math.exp(-z*z/2),
                        low, high, epsabs=0, epsrel=1e-10)[0]
        a_int.append(sigma * integral)
    t_int = [sigma * math.sqrt(2*math.pi) * math.erf(math.pi / (math.sqrt(2) * sigma))
             for sigma in sigmas[3:]]
    standard_volume = 1e24 / (AVOGADRO * concentration)
    return -rt * (sum(map(math.log, [r_int, *a_int, *t_int])) - math.log(8 * math.pi**2 * standard_volume))


@dataclass(frozen=True)
class Leg:
    value: float
    temperature: float
    identity: dict
    estimator: str
    standard_error: float | None


def read_leg(path: Path, role: str) -> Leg:
    payload, _ = read_bundle(path, DataType.ALCHEMICAL_ESTIMATE)
    info = payload["metadata"]
    identity = info.get("leg_identity")
    if not isinstance(identity, dict) or identity.get("role") != role:
        raise ValidationError(f"{path.name} 需要明确声明循环分支 {role}。")
    estimator = info.get("estimator")
    if info.get("quantity") != "relative_alchemical_leg" or estimator not in {"bar", "mbar", "ti_trapezoid", "ti_vector"}:
        raise ValidationError("结合循环需要 BAR、MBAR 或 TI 的炼金分支估计。")
    value = info.get("end_to_end_delta_g_kj_mol", info.get("delta_g_kj_mol"))
    temperature = info.get("temperature_K")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (value, temperature)) or temperature <= 0:
        raise ValidationError("分支估计须有有限的能量差与绝对温度。")
    error = info.get("block_se_kj_mol")
    if error is not None and (type(error) not in (int, float) or not math.isfinite(error) or error < 0):
        raise ValidationError("分支不确定度的单位或数值无效。")
    return Leg(value, temperature, identity, estimator, error)


def _matching_legs(inputs, roles, temperature, keys):
    if len(set(inputs.values())) != len(inputs):
        raise ValidationError("不同循环分支需要各自的独立结果清单。")
    legs = [read_leg(inputs[key], role) for key, role in roles]
    for leg in legs:
        if abs(leg.temperature - temperature) > 0.01:
            raise ValidationError("结合循环各分支温度必须匹配。")
    for name, members in keys:
        values = [legs[i].identity.get(name) for i in members]
        if any(not isinstance(v, str) or v in {"", "unspecified", "none"} for v in values) or len(set(values)) != 1:
            raise ValidationError(f"循环分支中的 {name} 需显式填写且保持一致。")
    return legs


def _correction(params):
    value = params["additional_correction_kj_mol"]
    recorded = params["correction_reference"] not in {"none", "unspecified"}
    if (value != 0 or params["net_charge_change_e"] != 0) and not recorded:
        raise ValidationError("电荷变化或额外修正须登记计算方法及出处。")
    return value


def _cycle_result(folder, terms, estimator, names, params, legs):
    report = folder / "binding-cycle.csv"
    total = math.fsum(value * sign for _, value, sign in terms)
    with report.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["term", "native_delta_g_kj_mol", "coefficient", "contribution_kj_mol"])
        writer.writerows((label, value, sign, sign * value) for label, value, sign in terms)
        writer.writerow(["total", "", "", total])
    uncertainty = None
    if params["independent_leg_errors_reviewed"] and all(leg.standard_error is not None for leg in legs):
        if params["additional_correction_kj_mol"] == 0 or params["correction_uncertainty_reviewed"]:
            uncertainty = math.hypot(*(leg.standard_error for leg in legs), params["correction_se_kj_mol"])
    return {"cycle_table": report}, {
        "estimator": estimator, "delta_g_kj_mol": total, "temperature_K": params["temperature_K"],
        "quantity": "standard_binding_free_energy" if estimator == "abfe_double_decoupling" else "relative_binding_free_energy",
        "reported_standard_error_kj_mol": uncertainty, "cycle_identity": names,
        "correction_reference": params["correction_reference"], "net_charge_change_e": params["net_charge_change_e"],
        "interpretation": "Cycle estimate after endpoint and sign review. Uncertainty omits discretization and model error.",
    }


def run_binding_cycle(method, inputs, params, folder, _gmx, _command):
    if not params["cycle_reviewed"]:
        raise ValidationError("请先核对各分支的端点、方向、受体/配体构型和参考态。")
    temperature = params["temperature_K"]
    correction = _correction(params)
    if method == "rbfe_cycle":
        legs = _matching_legs(inputs, (("complex", "rbfe_complex_a_to_b"), ("solution", "rbfe_solution_a_to_b")),
                              temperature, (("ligand_a", (0, 1)), ("ligand_b", (0, 1))))
        bound, solution = legs
        ids = {key: bound.identity.get(key) for key in ("ligand_a", "ligand_b", "receptor_id")}
        if ids["ligand_a"] == ids["ligand_b"] or ids["receptor_id"] in {None, "", "unspecified", "none"}:
            raise ValidationError("相对结合循环要求不同的配体 A/B 与明确的共同受体。")
        terms = [("complex_A_to_B", bound.value, 1), ("solution_A_to_B", solution.value, -1),
                 ("additional_signed_correction", correction, 1)]
        return _cycle_result(folder, terms, "rbfe_two_leg_cycle", ids, params, legs)

    roles = (("solvent_decouple", "abfe_solution_decouple"),
             ("bound_decouple", "abfe_complex_decouple_restrained"),
             ("bound_attach", "abfe_complex_attach_restraints"))
    legs = _matching_legs(inputs, roles, temperature,
                          (("ligand_a", (0, 1, 2)), ("receptor_id", (1, 2)), ("restraint_id", (1, 2))))
    sol, bound, attach = legs
    constants = [params[key] for key in ("k_distance", "k_angle_1", "k_angle_2", "k_torsion_1", "k_torsion_2", "k_torsion_3")]
    standard_attach = boresch_attach_kj_mol(temperature, params["concentration_M"], params["distance_nm"],
                                           (params["angle_1_deg"], params["angle_2_deg"]), constants)
    terms = [("solution_decouple", sol.value, 1), ("decoupled_standard_restraint_attach", standard_attach, 1),
             ("restrained_complex_decouple", bound.value, -1), ("coupled_complex_attach", attach.value, -1),
             ("additional_signed_correction", correction, 1)]
    ids = {key: bound.identity[key] for key in ("ligand_a", "receptor_id", "restraint_id")}
    ids["concentration_M"] = params["concentration_M"]
    return _cycle_result(folder, terms, "abfe_double_decoupling", ids, params, legs)


def run_rbfe_closure(_method, inputs, params, folder, _gmx, _command):
    if len(set(inputs.values())) != 3:
        raise ValidationError("三角闭合检验需要三条不同的 RBFE 边。")
    records = [read_bundle(inputs[name], DataType.BINDING_ESTIMATE)[0]["metadata"]
               for name in ("edge_ab", "edge_bc", "edge_ca")]
    ids = [info.get("cycle_identity", {}) for info in records]
    if any(info.get("estimator") != "rbfe_two_leg_cycle" for info in records):
        raise ValidationError("闭合检验只接收 RBFE 循环结果。")
    expected = [(params["ligand_a"], params["ligand_b"]), (params["ligand_b"], params["ligand_c"]),
                (params["ligand_c"], params["ligand_a"])]
    if len({state for pair in expected for state in pair}) != 3:
        raise ValidationError("闭合检验需要三个不同配体。")
    for identity, (a, b) in zip(ids, expected):
        if {identity.get("ligand_a"), identity.get("ligand_b")} != {a, b}:
            raise ValidationError("RBFE 边的配体身份与输入的闭合回路不匹配。")
    if any(identity.get("receptor_id") != ids[0].get("receptor_id") for identity in ids):
        raise ValidationError("闭合检验须使用同一受体。")
    temperature = records[0]["temperature_K"]
    if any(abs(info["temperature_K"] - temperature) > 0.01 for info in records):
        raise ValidationError("所有 RBFE 边须使用同一温度。")
    signed = [info["delta_g_kj_mol"] * (1 if identity["ligand_a"] == a else -1)
              for info, identity, (a, _) in zip(records, ids, expected)]
    closure_error = math.fsum(signed)
    report = folder / "cycle-closure.csv"
    with report.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["from_ligand", "to_ligand", "directed_delta_g_kj_mol"])
        writer.writerows([a, b, value] for (a, b), value in zip(expected, signed))
        writer.writerow(["closure", "", closure_error])
    return {"cycle_closure": report}, {"estimator": "rbfe_triangle_closure", "closure_error_kj_mol": closure_error,
                                       "temperature_K": temperature, "interpretation": "A diagnostic, not evidence of convergence."}
