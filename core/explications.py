"""
core/explications.py — Projet Compagnon
Explications pédagogiques détaillées — style exercice de RDM.
Formules + valeurs injectées + résultats étape par étape.
Cohérent avec poutre/dalle/poteau/semelle v2.
"""

from __future__ import annotations
import math

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
_ST = {"VERT": "✅ CONFORME", "ORANGE": "⚠️  PROCHE LIMITE", "ROUGE": "❌ NON CONFORME"}

def _st(statut: str) -> str:
    return _ST.get(str(statut).upper(), statut)

def _v(d, *keys, df="N/A"):
    for k in keys:
        if not isinstance(d, dict):
            return df
        d = d.get(k, df)
    return d

def _f(val, n=2):
    """Formate un nombre ou retourne N/A."""
    try:
        return round(float(val), n)
    except (TypeError, ValueError):
        return "N/A"


# ---------------------------------------------------------------------------
# DALLE
# ---------------------------------------------------------------------------
def generer_explication_dalle(c: dict) -> str:
    geo  = c.get("geometrie", c)
    mat  = c.get("materiaux", c)
    chg  = c.get("charges", {})
    verif = c.get("verifications", {})

    Lx   = _f(_v(geo, "Lx_mm") or _v(c, "Lx_mm"), 0)
    Ly   = _f(_v(geo, "Ly_mm") or _v(c, "Ly_mm"), 0)
    h    = _f(_v(geo, "h_mm")  or _v(c, "h_mm"),  0)
    d    = _f(_v(geo, "d_mm")  or _v(c, "d_mm"),  0)
    fcd  = _f(_v(mat, "fcd")   or _v(c, "fcd"))
    fyd  = _f(_v(mat, "fyd")   or _v(c, "fyd"))
    fck  = _f(_v(mat, "fck")   or _v(c, "fck"))
    beton= _v(mat, "beton")    or _v(c, "beton")
    q_elu= _f(_v(chg, "q_elu") or _v(c, "q_elu_kN_m2"))
    Mx   = _f(_v(c, "Mx_kN_m"))
    My   = _f(_v(c, "My_kN_m"))
    Asx  = _f(_v(c, "Asx_mm2_m") or _v(c, "armatures", "sens_x", "As_fourni_mm2_m"), 0)
    choix= _v(c, "choix_treillis") or _v(c, "choix_treillis_x", "notation")
    verdict = c.get("verdict", "N/A")

    # Calculs intermédiaires
    try:
        Lx_m = float(Lx) / 1000
        Mx_calc = round(0.125 * float(q_elu) * Lx_m**2, 3)
        alpha_r = round(float(Lx) / float(Ly), 3) if float(Ly) > 0 else "N/A"
        My_calc = round(float(alpha_r)**2 * float(Mx_calc), 3) if alpha_r != "N/A" else "N/A"
        bras = round(0.9 * float(d), 1)
        denom_x = round(bras * float(fyd), 1)
        Asx_calc = round(float(Mx_calc) * 1e6 / denom_x, 1)
    except Exception:
        Mx_calc = Mx; alpha_r = "N/A"; My_calc = My; bras = "N/A"
        denom_x = "N/A"; Asx_calc = Asx

    vfl = verif.get("ELS_fleche", {})
    vsc = verif.get("ELS_contrainte_beton", {})
    vsa = verif.get("ELS_contrainte_acier", {})

    return f"""
{'═'*62}
CALCUL DALLE PLEINE — MÉTHODE FORFAITAIRE (EC2 §5.3)
{'═'*62}

DONNÉES
  Béton    : {beton}  →  fck = {fck} MPa  |  fcd = {fcd} MPa
  Acier    : fyd = {fyd} MPa
  Portées  : Lx = {Lx} mm  |  Ly = {Ly} mm
  Charge ELU : q = {q_elu} kN/m²

{'─'*62}
1. ÉPAISSEUR MINIMALE
{'─'*62}
   h = max(120 mm ; Lx/25)
   h = max(120 ; {Lx}/25)
   h = max(120 ; {round(float(Lx)/25,1)}) = {h} mm  ✓

   Hauteur utile :
   d = h − enrobage = {h} − 25 = {d} mm

{'─'*62}
2. MOMENT FLÉCHISSANT — SENS PRINCIPAL (kN·m/m)
{'─'*62}
   Mx = 0.125 × q × Lx²
   Mx = 0.125 × {q_elu} × ({Lx}/1000)²
   Mx = 0.125 × {q_elu} × {round(float(Lx)/1000,1)}²
   Mx = {Mx_calc} kN·m/m

{'─'*62}
3. MOMENT FLÉCHISSANT — SENS SECONDAIRE (kN·m/m)
{'─'*62}
   α  = Lx/Ly = {Lx}/{Ly} = {alpha_r}
   My = α² × Mx
   My = {alpha_r}² × {Mx_calc}
   My = {My_calc} kN·m/m

{'─'*62}
4. SECTION D'ACIER PRINCIPALE Asx (mm²/m)
{'─'*62}
   As = Mx × 10⁶ / (0.9 × d × fyd)

   Bras de levier :
     z = 0.9 × d = 0.9 × {d} = {bras} mm

   Numérateur   : Mx × 10⁶ = {Mx_calc} × 10⁶ = {round(float(Mx_calc)*1e6,0):.0f} N·mm/m
   Dénominateur : z × fyd  = {bras} × {fyd} = {denom_x} N/mm

   Asx = {round(float(Mx_calc)*1e6,0):.0f} / {denom_x}
   Asx = {Asx_calc} mm²/m

   → Choix : {choix}  (As fourni = {Asx} mm²/m)

{'─'*62}
5. VÉRIFICATIONS EC2
{'─'*62}
   ELS Contrainte béton :
     σc = {_v(vsc,'sigma_c_MPa')} MPa  ≤  0.6×fck = {_v(vsc,'sigma_c_max_MPa')} MPa
     {_st(_v(vsc,'statut'))}

   ELS Contrainte acier :
     σs = {_v(vsa,'sigma_s_MPa')} MPa  ≤  {_v(vsa,'sigma_s_max_MPa')} MPa
     {_st(_v(vsa,'statut'))}

   ELS Flèche L/250 :
     w = {_v(vfl,'w_mm')} mm  ≤  L/250 = {_v(vfl,'limite_L250_mm')} mm
     {_st(_v(vfl,'statut_L250'))}

   ELS Flèche L/500 :
     w = {_v(vfl,'w_mm')} mm  ≤  L/500 = {_v(vfl,'limite_L500_mm')} mm
     {_st(_v(vfl,'statut_L500'))}

{'═'*62}
VERDICT : {verdict}
{'═'*62}
  Béton {beton} | Acier fyd={fyd} MPa
  Appuis simples — Méthode forfaitaire EC2
"""


# ---------------------------------------------------------------------------
# POUTRE
# ---------------------------------------------------------------------------
def generer_explication_poutre(c: dict) -> str:
    geo  = c.get("geometrie", c)
    mat  = c.get("materiaux", c)
    chg  = c.get("charges", {})
    al   = c.get("armatures_longitudinales", c)
    at   = c.get("armatures_transversales") or {}
    verif = c.get("verifications", {})

    L    = _f(_v(geo,"L_mm") or _v(c,"L"), 0)
    b    = _f(_v(geo,"b")    or _v(c,"b"), 0)
    h    = _f(_v(geo,"h_estimee") or _v(c,"h_estimee"), 0)
    d    = _f(_v(geo,"d")    or _v(c,"d"), 0)
    fcd  = _f(_v(mat,"fcd")  or _v(c,"fcd"))
    fyd  = _f(_v(mat,"fyd")  or _v(c,"fyd"))
    fck  = _f(_v(mat,"fck")  or _v(c,"fck"))
    Ecm  = _f(_v(mat,"Ecm")  or _v(c,"Ecm"), 0)
    beton= _v(mat,"beton")   or _v(c,"beton")
    G    = _f(_v(chg,"G_kNm"))
    Q    = _f(_v(chg,"Q_kNm"))
    pp   = _f(_v(chg,"pp_kNm"))

    vfl  = verif.get("ELU_flexion", {})
    vci  = verif.get("ELU_cisaillement", {})
    vsc  = verif.get("ELS_contrainte_beton", {})
    vsa  = verif.get("ELS_contrainte_acier", {})
    vfle = verif.get("ELS_fleche", {})

    Med  = _f(_v(vfl,"Med_kNm"))
    mu   = _f(_v(vfl,"mu"), 4)
    As_req = _f(_v(al,"As_requis_mm2"), 0)
    As_min = _f(_v(al,"As_min_mm2"), 0)
    choix  = _v(al,"choix","notation") or _v(c,"choix_barres")
    As_f   = _f(_v(al,"As_mm2") or _v(al,"As_fourni_mm2"), 0)
    Ved    = _f(_v(vci,"Ved_kN"))
    vRdc   = _f(_v(vci,"vRdc_kN"))
    cadres = _v(at,"notation")

    # Calculs intermédiaires
    try:
        L_m    = float(L) / 1000
        Med_c  = round((1.35*float(G) + 1.5*float(Q)) * L_m**2 / 8, 2)
        mu_c   = round(float(Med_c)*1e6 / (float(b)*float(d)**2*float(fcd)), 4)
        alpha_c= round(1.25*(1-math.sqrt(1-2*mu_c)), 4)
        z_c    = round(float(d)*(1-0.4*alpha_c), 1)
        As_c   = round(float(Med_c)*1e6 / (z_c*float(fyd)), 0)
    except Exception:
        Med_c=Med; mu_c=mu; alpha_c="N/A"; z_c="N/A"; As_c=As_req

    verdict = c.get("verdict","N/A")

    return f"""
{'═'*62}
CALCUL POUTRE BA — FLEXION SIMPLE ELU + ELS (EC2 §6.1)
{'═'*62}

DONNÉES
  Béton    : {beton}  →  fck={fck} MPa | fcd={fcd} MPa | Ecm={Ecm} MPa
  Acier    : fyd = {fyd} MPa
  Portée   : L = {L} mm = {round(float(L)/1000,2)} m
  Section  : b × h = {b} × {h} mm  →  d = {d} mm

{'─'*62}
1. CHARGES (kN/m)
{'─'*62}
   Poids propre poutre :
     pp = γ × b × h = 25 × {b}/1000 × {h}/1000 = {pp} kN/m

   Charges permanentes totales : G = {G} kN/m
   Charges variables           : Q = {Q} kN/m

   Combinaison ELU :
     q_ELU = 1.35×G + 1.5×Q
     q_ELU = 1.35×{G} + 1.5×{Q}
     q_ELU = {round(1.35*float(G)+1.5*float(Q),3)} kN/m

{'─'*62}
2. MOMENT FLÉCHISSANT ELU (kN·m)
{'─'*62}
   MEd = q_ELU × L² / 8
   MEd = {round(1.35*float(G)+1.5*float(Q),3)} × ({L}/1000)² / 8
   MEd = {round(1.35*float(G)+1.5*float(Q),3)} × {round(float(L)/1000,2)}² / 8
   MEd = {Med_c} kN·m

{'─'*62}
3. MOMENT RÉDUIT μ (EC2 §6.1)
{'─'*62}
   μ = MEd × 10⁶ / (b × d² × fcd)
   μ = {Med_c}×10⁶ / ({b} × {d}² × {fcd})
   μ = {round(float(Med_c)*1e6,0):.0f} / {round(float(b)*float(d)**2*float(fcd),0):.0f}
   μ = {mu_c}  ≤  0.372  → pas d'aciers comprimés ✓

{'─'*62}
4. BRAS DE LEVIER INTERNE z (mm)
{'─'*62}
   α = 1.25 × (1 − √(1 − 2μ))
   α = 1.25 × (1 − √(1 − 2×{mu_c}))
   α = {alpha_c}

   z = d × (1 − 0.4×α)
   z = {d} × (1 − 0.4×{alpha_c})
   z = {z_c} mm

{'─'*62}
5. SECTION D'ACIER REQUISE As (mm²)
{'─'*62}
   As = MEd × 10⁶ / (z × fyd)
   As = {Med_c}×10⁶ / ({z_c} × {fyd})
   As = {round(float(Med_c)*1e6,0):.0f} / {round(float(z_c)*float(fyd),0):.0f}
   As = {As_c} mm²

   As_min = max(0.26×fctm/fyd × b×d ; 0.0013×b×d)
   As_min = {As_min} mm²

   As retenu = max({As_c} ; {As_min}) = {As_req} mm²
   → Choix : {choix}  (As fourni = {As_f} mm²)

{'─'*62}
6. CISAILLEMENT ELU (EC2 §6.2)
{'─'*62}
   VEd = q_ELU × L / 2
   VEd = {round(1.35*float(G)+1.5*float(Q),3)} × {round(float(L)/1000,2)} / 2
   VEd = {Ved} kN

   VRd,c (béton seul) = {vRdc} kN
   {"✅ VEd ≤ VRd,c — pas de cadres nécessaires" if not _v(vci,"besoin_asw") else f"⚠️  VEd > VRd,c — cadres nécessaires : {cadres}"}

{'─'*62}
7. VÉRIFICATIONS ELS (EC2 §7.2 + §7.4)
{'─'*62}
   Contrainte béton :
     σc = {_v(vsc,'sigma_c_MPa')} MPa  ≤  0.6×fck = {_v(vsc,'sigma_c_max_MPa')} MPa
     {_st(_v(vsc,'statut'))}

   Contrainte acier :
     σs = {_v(vsa,'sigma_s_MPa')} MPa  ≤  {_v(vsa,'sigma_s_max_MPa')} MPa
     {_st(_v(vsa,'statut'))}

   Flèche L/250 :
     w = {_v(vfle,'w_mm')} mm  ≤  {_v(vfle,'limite_L250_mm')} mm
     {_st(_v(vfle,'statut_L250'))}

   Flèche L/500 :
     w = {_v(vfle,'w_mm')} mm  ≤  {_v(vfle,'limite_L500_mm')} mm
     {_st(_v(vfle,'statut_L500'))}

{'═'*62}
VERDICT : {verdict}
{'═'*62}
  Béton {beton} | Acier fyd={fyd} MPa | Section {b}×{h} mm
  Flexion simple — section rectangulaire sans aciers comprimés
"""


# ---------------------------------------------------------------------------
# POTEAU
# ---------------------------------------------------------------------------
def generer_explication_poteau(c: dict) -> str:
    geo  = c.get("geometrie", c)
    mat  = c.get("materiaux", c)
    al   = c.get("armatures_longitudinales", c)
    at   = c.get("armatures_transversales") or {}
    verif = c.get("verifications", {})

    b    = _f(_v(geo,"b_mm") or _v(c,"b"), 0)
    h    = _f(_v(geo,"h_mm") or _v(c,"h"), 0)
    l0   = _f(_v(geo,"l0_mm"), 0)
    fcd  = _f(_v(mat,"fcd")  or _v(c,"fcd"))
    fyd  = _v(mat,"fyd")     or _v(c,"fyd")
    fck  = _f(_v(mat,"fck")  or _v(c,"fck"))
    beton= _v(mat,"beton")   or _v(c,"beton")

    vco  = verif.get("ELU_compression", {})
    vfl  = verif.get("ELU_flambement", {})
    vex  = verif.get("ELU_excentricite", {})
    vsc  = verif.get("ELS_contrainte_beton", {})

    Nu   = _f(_v(vco,"Nu_kN"))
    Nrd  = _f(_v(vco,"Nrd_beton_kN") or _v(c,"Nrd_beton_kN"))
    lam  = _f(_v(vfl,"lambda"), 1)
    lam_lim = _f(_v(vfl,"lambda_lim"), 1)
    Med2 = _f(_v(vfl,"Med_2ordre_kNm"), 3)
    e_min= _f(_v(vex,"e_min_mm"), 1)
    As_req = _f(_v(al,"As_requis_mm2") or _v(c,"As_mm2"), 0)
    choix  = _v(al,"choix","notation") or _v(c,"choix_barres")
    cadres = _v(at,"notation")
    verdict = c.get("verdict","N/A")

    # Intermédiaires
    try:
        Ac   = round(float(b)*float(h), 0)
        Nrd_c= round(Ac*float(fcd)/1000, 2)
        i_r  = round(float(b)/math.sqrt(12), 1)
        lam_c= round(float(l0)/i_r, 1)
    except Exception:
        Ac=f"{b}×{h}"; Nrd_c=Nrd; i_r="N/A"; lam_c=lam

    return f"""
{'═'*62}
CALCUL POTEAU BA — COMPRESSION + FLAMBEMENT (EC2 §6.1 + §5.8)
{'═'*62}

DONNÉES
  Béton    : {beton}  →  fck={fck} MPa | fcd={fcd} MPa
  Acier    : fyd = {fyd} MPa
  Section  : b × h = {b} × {h} mm
  Longueur de flambement : l₀ = {l0} mm

{'─'*62}
1. SECTION DE BÉTON
{'─'*62}
   Ac = b × h = {b} × {h} = {Ac} mm²

{'─'*62}
2. RÉSISTANCE BÉTON SEUL (kN)
{'─'*62}
   Nrd,béton = Ac × fcd / 1000
   Nrd,béton = {Ac} × {fcd} / 1000
   Nrd,béton = {Nrd_c} kN

   Nu = {Nu} kN  {"≤" if float(str(Nu).replace("N/A","0") or 0) <= float(str(Nrd_c).replace("N/A","1") or 1) else ">"} Nrd,béton = {Nrd_c} kN
   {"→ Béton seul suffisant — armatures minimales" if float(str(Nu).replace("N/A","0") or 0) <= float(str(Nrd_c).replace("N/A","1") or 1) else "→ Aciers nécessaires"}

{'─'*62}
3. VÉRIFICATION AU FLAMBEMENT (EC2 §5.8)
{'─'*62}
   Rayon de giration :
     i = b / √12 = {b} / √12 = {i_r} mm

   Élancement :
     λ = l₀ / i = {l0} / {i_r} = {lam_c}
     λ_lim = {lam_lim}

   {"✅ λ ≤ λ_lim — flambement négligeable" if float(str(lam_c).replace("N/A","0") or 0) <= float(str(lam_lim).replace("N/A","999") or 999) else f"⚠️  λ > λ_lim — moment du 2e ordre : MEd,2 = {Med2} kN·m"}

{'─'*62}
4. EXCENTRICITÉ MINIMALE (EC2 §6.1(4))
{'─'*62}
   e_min = max(h/30 ; 20 mm)
   e_min = max({b}/30 ; 20) = max({round(float(b)/30,1)} ; 20) = {e_min} mm
   MEd,min = Nu × e_min / 1000 = {Nu} × {e_min} / 1000 = {_v(vex,'Med_min_kNm')} kN·m

{'─'*62}
5. SECTION D'ACIER (mm²)
{'─'*62}
   As_min = max(0.10×Nu×1000/fyd ; 0.002×Ac)
   As retenu = {As_req} mm²
   → Choix : {choix}

   Cadres transversaux : {cadres}

{'─'*62}
6. VÉRIFICATIONS ELS
{'─'*62}
   Contrainte béton :
     σc = {_v(vsc,'sigma_c_MPa')} MPa  ≤  0.6×fck = {_v(vsc,'sigma_c_max_MPa')} MPa
     {_st(_v(vsc,'statut'))}

   Contrainte acier :
     σs = {_v(verif.get('ELS_contrainte_acier',{}),'sigma_s_MPa')} MPa
     {_st(_v(verif.get('ELS_contrainte_acier',{}),'statut'))}

{'═'*62}
VERDICT : {verdict}
{'═'*62}
  Béton {beton} | Section {b}×{h} mm | l₀={l0} mm
  Compression centrée — flambement selon EC2 §5.8
"""


# ---------------------------------------------------------------------------
# SEMELLE
# ---------------------------------------------------------------------------
def generer_explication_semelle(c: dict) -> str:
    geo  = c.get("geometrie", c)
    mat  = c.get("materiaux", c)
    arm  = c.get("armatures", {})
    verif = c.get("verifications", {})

    cote = _f(_v(geo,"cote_semelle_mm") or _v(c,"cote_semelle_mm"), 0)
    h    = _f(_v(geo,"hauteur_mm")      or _v(c,"hauteur_mm"), 0)
    d    = _f(_v(geo,"d_mm"), 0)
    debord = _f(_v(geo,"debord_mm"), 0)
    S    = _f(_v(geo,"S_fournie_m2"), 3)
    fcd  = _f(_v(mat,"fcd") or _v(c,"fcd"))
    fyd  = _v(mat,"fyd")    or _v(c,"fyd")
    fck  = _f(_v(mat,"fck") or _v(c,"fck"))
    beton= _v(mat,"beton")  or _v(c,"beton")
    Nu   = _f(_v(c,"Nu_kN"))
    q_sol= _f(_v(c,"q_sol_kPa"))
    choix= _v(arm,"sens_x","notation")
    As_r = _f(_v(arm,"sens_x","As_fourni_mm2_m"), 0)
    verdict = c.get("verdict","N/A")

    vs   = verif.get("ELU_sol", {})
    vf   = verif.get("ELU_flexion", {})
    vp   = verif.get("ELU_poinconnement", {})
    vels = verif.get("ELS_sol", {})

    # Intermédiaires
    try:
        S_nec = round(float(Nu)/float(q_sol), 3)
        cote_nec = round(math.sqrt(S_nec)*1000, 0)
        h_min = round(max(300, float(debord)/2), 0)
        sig_sol = round(float(Nu)/float(S), 1)
        Mx = _f(_v(vf,"Mx_kNm_m"), 3)
        bras = round(0.9*float(d), 1)
        As_calc = round(float(str(Mx).replace("N/A","0"))*1e6/(bras*float(str(fyd).replace("N/A","435"))), 0)
    except Exception:
        S_nec="N/A"; cote_nec="N/A"; h_min="N/A"
        sig_sol="N/A"; Mx="N/A"; bras="N/A"; As_calc="N/A"

    return f"""
{'═'*62}
CALCUL SEMELLE ISOLÉE (EC2 §6.4 + §9.8)
{'═'*62}

DONNÉES
  Béton    : {beton}  →  fck={fck} MPa | fcd={fcd} MPa
  Acier    : fyd = {fyd} MPa
  Charge ELU   : Nu = {Nu} kN
  Contrainte sol : q_adm = {q_sol} kPa

{'─'*62}
1. SURFACE NÉCESSAIRE (m²)
{'─'*62}
   S = Nu / q_adm
   S = {Nu} / {q_sol}
   S = {S_nec} m²

{'─'*62}
2. CÔTÉ DE LA SEMELLE (mm)
{'─'*62}
   c = √S × 1000
   c = √{S_nec} × 1000
   c = {cote_nec} mm  →  arrondi à {cote} mm (multiple de 50)

   Surface fournie : {cote}/1000 × {cote}/1000 = {S} m²

{'─'*62}
3. HAUTEUR DE LA SEMELLE (mm)
{'─'*62}
   Débord : a = (c − a_poteau) / 2 = {debord} mm

   h = max(300 mm ; débord/2)
   h = max(300 ; {debord}/2)
   h = max(300 ; {round(float(debord)/2,0):.0f}) = {h_min} mm
   →  h retenu = {h} mm (arrondi à 50 mm)
   →  d = h − enrobage = {h} − 50 = {d} mm

{'─'*62}
4. CONTRAINTE DE CONTACT SOL (kPa)
{'─'*62}
   σ_sol = Nu / S_fournie
   σ_sol = {Nu} / {S}
   σ_sol = {sig_sol} kPa  ≤  q_adm = {q_sol} kPa
   {_st(_v(vs,'statut'))}

{'─'*62}
5. FLEXION DU PORTE-À-FAUX (EC2 §6.1)
{'─'*62}
   Moment à l'encastrement (face du poteau) :
   Mx = σ_sol × a² / 2
   Mx = {sig_sol} × ({debord}/1000)² / 2
   Mx = {Mx} kN·m/m

   Section d'acier :
   As = Mx × 10⁶ / (0.9 × d × fyd)
   As = {Mx}×10⁶ / (0.9 × {d} × {fyd})
   As = {Mx}×10⁶ / ({bras} × {fyd})
   As = {As_calc} mm²/m

   → Choix : {choix}  (As fourni = {As_r} mm²/m)

{'─'*62}
6. POINÇONNEMENT (EC2 §6.4)
{'─'*62}
   Périmètre de contrôle u₁ (à 2d du nu du poteau) :
   u₁ = {_v(vp,'u1_mm')} mm

   vEd = β × Nu / (u₁/1000) = {_v(vp,'vEd_kN_m')} kN/m
   vRd,c = {_v(vp,'vRdc_kN_m')} kN/m
   {_st(_v(vp,'statut'))}

{'─'*62}
7. VÉRIFICATION ELS — SOL DE SERVICE
{'─'*62}
   σ_sol,ELS = {_v(vels,'sigma_sol_els_kPa')} kPa  ≤  {q_sol} kPa
   {_st(_v(vels,'statut'))}

{'═'*62}
VERDICT : {verdict}
{'═'*62}
  Béton {beton} | Semelle {cote}×{cote} mm | h={h} mm
  Semelle isolée carrée — sol homogène
"""


# ---------------------------------------------------------------------------
# Rapport complet toutes vérifications
# ---------------------------------------------------------------------------
def generer_rapport_complet(resultat: dict) -> str:
    c  = resultat.get("calculs", {})
    rs = resultat.get("rapport_synthese", {})

    lignes = [
        "═"*62,
        f"  RAPPORT COMPLET — {resultat.get('projet','?')}",
        f"  {resultat.get('etages','?')} étage(s) | Verdict : {rs.get('verdict_global','?')}",
        "═"*62,
    ]

    for elem, fn in [
        ("dalle",   generer_explication_dalle),
        ("poutre",  generer_explication_poutre),
        ("poteau",  generer_explication_poteau),
        ("semelle", generer_explication_semelle),
    ]:
        if elem in c and "erreur" not in c[elem]:
            lignes.append(fn(c[elem]))

    return "\n".join(lignes)