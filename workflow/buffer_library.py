"""Built-in starting structures for automatic AMBER/GAFF2 buffer forms.

The records define connectivity and formal charge only.  They are inputs to
Open Babel + AmberTools/ACPYPE and are never treated as pre-reviewed force-field
parameters.  Generated ITP/GRO files still pass the normal import validators.
"""

from __future__ import annotations

from copy import deepcopy


BUFFER_FORM_LIBRARY = {
    "phosphate": {
        "pka": 7.20, "counter_cation": "K", "counter_anion": "CL",
        "forms": [
            {"label": "H2PO4-", "formal_charge": -1, "smiles": "O=P(O)(O)[O-]"},
            {"label": "HPO4^2-", "formal_charge": -2, "smiles": "O=P(O)([O-])[O-]"},
        ],
    },
    "PBS": {
        "pka": 7.20, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "H2PO4-", "formal_charge": -1, "smiles": "O=P(O)(O)[O-]"},
            {"label": "HPO4^2-", "formal_charge": -2, "smiles": "O=P(O)([O-])[O-]"},
        ],
    },
    "Tris": {
        "pka": 8.06, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Tris-H+", "formal_charge": 1, "smiles": "[NH3+]C(CO)(CO)CO"},
            {"label": "Tris", "formal_charge": 0, "smiles": "NC(CO)(CO)CO"},
        ],
    },
    "HEPES": {
        "pka": 7.48, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "HEPES zwitterion", "formal_charge": 0,
             "smiles": "OCCN1CC[NH+](CCS(=O)(=O)[O-])CC1"},
            {"label": "HEPES anion", "formal_charge": -1,
             "smiles": "OCCN1CCN(CCS(=O)(=O)[O-])CC1"},
        ],
    },
    "MOPS": {
        "pka": 7.20, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "MOPS zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CCC[NH+]1CCOCC1"},
            {"label": "MOPS anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCCN1CCOCC1"},
        ],
    },
    "MES": {
        "pka": 6.15, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "MES zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CC[NH+]1CCOCC1"},
            {"label": "MES anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCN1CCOCC1"},
        ],
    },
    "PIPES": {
        "pka": 6.76, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "PIPES neutral form", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CC[NH+]1CC[NH+](CCS(=O)(=O)[O-])CC1"},
            {"label": "PIPES monoanion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCN1CC[NH+](CCS(=O)(=O)[O-])CC1"},
        ],
    },
    "BES": {
        "pka": 7.09, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "BES zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CC[NH+](CCO)CCO"},
            {"label": "BES anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCN(CCO)CCO"},
        ],
    },
    "TES": {
        "pka": 7.40, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "TES zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CC[NH2+]C(CO)(CO)CO"},
            {"label": "TES anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCNC(CO)(CO)CO"},
        ],
    },
    "TAPS": {
        "pka": 8.44, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "TAPS zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CCC[NH2+]C(CO)(CO)CO"},
            {"label": "TAPS anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCCNC(CO)(CO)CO"},
        ],
    },
    "CHES": {
        "pka": 9.30, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "CHES zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CC[NH2+]C1CCCCC1"},
            {"label": "CHES anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCNC1CCCCC1"},
        ],
    },
    "CAPS": {
        "pka": 10.40, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "CAPS zwitterion", "formal_charge": 0,
             "smiles": "[O-]S(=O)(=O)CCC[NH2+]C1CCCCC1"},
            {"label": "CAPS anion", "formal_charge": -1,
             "smiles": "[O-]S(=O)(=O)CCCNC1CCCCC1"},
        ],
    },
    "acetate": {
        "pka": 4.76, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Acetic acid", "formal_charge": 0, "smiles": "CC(=O)O"},
            {"label": "Acetate", "formal_charge": -1, "smiles": "CC(=O)[O-]"},
        ],
    },
    "citrate": {
        "pka": 4.76, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Dihydrogen citrate", "formal_charge": -1,
             "smiles": "O=C(O)CC(O)(CC(=O)O)C(=O)[O-]"},
            {"label": "Hydrogen citrate", "formal_charge": -2,
             "smiles": "O=C([O-])CC(O)(CC(=O)O)C(=O)[O-]"},
        ],
    },
    "citrate-phosphate": {
        "pka": 4.76, "counter_cation": "NA", "counter_anion": "CL",
        "ratio_mode": "manual",
        "forms": [
            {"label": "Dihydrogen citrate", "formal_charge": -1,
             "smiles": "O=C(O)CC(O)(CC(=O)O)C(=O)[O-]"},
            {"label": "Hydrogen citrate", "formal_charge": -2,
             "smiles": "O=C([O-])CC(O)(CC(=O)O)C(=O)[O-]"},
            {"label": "H2PO4-", "formal_charge": -1, "smiles": "O=P(O)(O)[O-]"},
            {"label": "HPO4^2-", "formal_charge": -2, "smiles": "O=P(O)([O-])[O-]"},
        ],
    },
    "glycine": {
        "pka": 9.78, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Glycine zwitterion", "formal_charge": 0,
             "smiles": "[NH3+]CC(=O)[O-]"},
            {"label": "Glycinate", "formal_charge": -1,
             "smiles": "NCC(=O)[O-]"},
        ],
    },
    "histidine": {
        "pka": 6.00, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Histidinium", "formal_charge": 1,
             "smiles": "[NH3+]C(Cc1c[nH]c[nH+]1)C(=O)[O-]"},
            {"label": "Histidine zwitterion", "formal_charge": 0,
             "smiles": "[NH3+]C(Cc1c[nH]cn1)C(=O)[O-]"},
        ],
    },
    "succinate": {
        "pka": 5.64, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Hydrogen succinate", "formal_charge": -1,
             "smiles": "O=C(O)CCC(=O)[O-]"},
            {"label": "Succinate", "formal_charge": -2,
             "smiles": "[O-]C(=O)CCC(=O)[O-]"},
        ],
    },
    "bicarbonate": {
        "pka": 6.35, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Carbonic acid", "formal_charge": 0, "smiles": "O=C(O)O"},
            {"label": "Bicarbonate", "formal_charge": -1, "smiles": "O=C(O)[O-]"},
        ],
    },
    "borate": {
        "pka": 9.24, "counter_cation": "NA", "counter_anion": "CL",
        "forms": [
            {"label": "Boric acid", "formal_charge": 0, "smiles": "B(O)(O)O"},
            {"label": "Tetrahydroxyborate", "formal_charge": -1,
             "smiles": "[B-](O)(O)(O)O"},
        ],
    },
}


def buffer_form_template(buffer_id: str, target_ph: float | None = None) -> dict | None:
    """Return the nearest supported conjugate pair for the requested pH.

    Several common buffers have separated useful pKa values.  Selecting the
    conjugate pair here prevents, for example, a pH 2.5 glycine system from
    incorrectly using the pH 9.8 glycinate pair.
    """
    record = BUFFER_FORM_LIBRARY.get(str(buffer_id))
    if record is None:
        return None
    result = deepcopy(record)
    if target_ph is None:
        return result
    ph = float(target_ph)
    if buffer_id == "glycine" and ph < 6.0:
        result.update({
            "pka": 2.35,
            "forms": [
                {"label": "Glycinium", "formal_charge": 1, "smiles": "[NH3+]CC(=O)O"},
                {"label": "Glycine zwitterion", "formal_charge": 0,
                 "smiles": "[NH3+]CC(=O)[O-]"},
            ],
        })
    elif buffer_id == "succinate" and ph < 4.9:
        result.update({
            "pka": 4.21,
            "forms": [
                {"label": "Succinic acid", "formal_charge": 0,
                 "smiles": "O=C(O)CCC(=O)O"},
                {"label": "Hydrogen succinate", "formal_charge": -1,
                 "smiles": "O=C(O)CCC(=O)[O-]"},
            ],
        })
    elif buffer_id == "bicarbonate" and ph >= 8.8:
        result.update({
            "pka": 10.33,
            "forms": [
                {"label": "Bicarbonate", "formal_charge": -1,
                 "smiles": "O=C(O)[O-]"},
                {"label": "Carbonate", "formal_charge": -2,
                 "smiles": "O=C([O-])[O-]"},
            ],
        })
    elif buffer_id == "citrate" and ph < 3.9:
        result.update({
            "pka": 3.13,
            "forms": [
                {"label": "Citric acid", "formal_charge": 0,
                 "smiles": "O=C(O)CC(O)(CC(=O)O)C(=O)O"},
                {"label": "Dihydrogen citrate", "formal_charge": -1,
                 "smiles": "O=C(O)CC(O)(CC(=O)O)C(=O)[O-]"},
            ],
        })
    elif buffer_id == "citrate" and ph >= 5.6:
        result.update({
            "pka": 6.40,
            "forms": [
                {"label": "Hydrogen citrate", "formal_charge": -2,
                 "smiles": "O=C([O-])CC(O)(CC(=O)O)C(=O)[O-]"},
                {"label": "Citrate", "formal_charge": -3,
                 "smiles": "O=C([O-])CC(O)(CC(=O)[O-])C(=O)[O-]"},
            ],
        })
    return result


__all__ = ["BUFFER_FORM_LIBRARY", "buffer_form_template"]
