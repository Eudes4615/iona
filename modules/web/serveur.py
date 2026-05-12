"""
modules/web/serveur.py — Projet Compagnon
Interface web légère pour IONA — accessible depuis navigateur sur réseau local.

Enrichissements v2 :
  - Cohérence avec modules v2 (clés imbriquées poutre/poteau/semelle)
  - Nouvelle route /api/estimation
  - Nouvelle route /api/rapport (génère PDF + retourne le chemin)
  - Nouvelle route /api/verif (vérificateur seul)
  - CORS activé pour usage depuis mobile sur réseau local
  - Gestion d'erreurs granulaire par route
  - Interface : onglet Estimation + bouton Rapport PDF
  - quick_check : gère les résultats v2 (type ou dalle/poutre/...)
"""

import http.server
import json
import urllib.parse
import threading
from pathlib import Path
from datetime import datetime

PORT = 8080
ROOT = Path(__file__).resolve().parent.parent.parent

# ---------------------------------------------------------------------------
# Helpers accès sécurisé résultats v2
# ---------------------------------------------------------------------------
def _v(d, *keys, df="N/A"):
    for k in keys:
        if not isinstance(d, dict):
            return df
        d = d.get(k, df)
    return d

def _fmt_quick(r: dict) -> str:
    """Formate un résultat quick_check v2 pour affichage web."""
    if not r:
        return "Aucun résultat"
    if "dalle" in r and "poutre" in r:
        # quick_all
        lignes = ["APERÇU PROJET COMPLET", "─"*40]
        for elem, label in [("dalle","Dalle"),("poutre","Poutre"),
                             ("poteau","Poteau"),("semelle","Semelle")]:
            e = r.get(elem, {})
            lignes.append(f"{label:<10} : {e.get('section_estimee', e.get('epaisseur_estimee','?'))} | {e.get('verdict','?')}")
        return "\n".join(lignes)

    lignes = [
        f"{'─'*40}",
        f"  {r.get('type','?').upper()}",
        f"{'─'*40}",
        f"  Portée/Charge  : {r.get('portee', r.get('charge','N/A'))}",
        f"  Section        : {r.get('section_estimee', r.get('epaisseur_estimee','N/A'))}",
        f"  Ferraillage    : {r.get('ferraillage', r.get('treillis_x','N/A'))}",
        f"  Moment ELU     : {r.get('moment_ELU', r.get('Mx','N/A'))}",
        f"  Verdict        : {r.get('verdict','N/A')}",
        f"{'─'*40}",
        f"  {r.get('detail','')}",
    ]
    return "\n".join(lignes)

def _fmt_projet(r: dict) -> str:
    """Formate un résultat chainer_et_calculer pour affichage web."""
    c  = r.get("calculs", {})
    rs = r.get("rapport_synthese", {})

    def gv(*keys): return _v(c, *keys)

    lignes = [
        f"{'═'*50}",
        f"  {r.get('projet','?')} — {r.get('etages','?')} étage(s)",
        f"{'─'*50}",
        f"  Dalle   : h={gv('dalle','h_mm')}mm | {gv('dalle','choix_treillis')}",
        f"            {gv('dalle','verdict')}",
        f"{'─'*50}",
        f"  Poutre  : {gv('poutre','geometrie','b')}×{gv('poutre','geometrie','h_estimee')}mm",
        f"            {gv('poutre','armatures_longitudinales','choix','notation')}",
        f"            {gv('poutre','verdict')}",
        f"{'─'*50}",
        f"  Poteau  : {gv('poteau','geometrie','b_mm')}×{gv('poteau','geometrie','h_mm')}mm",
        f"            {gv('poteau','armatures_longitudinales','choix','notation')}",
        f"            {gv('poteau','verdict')}",
        f"{'─'*50}",
        f"  Semelle : {gv('semelle','cote_semelle_mm')}×{gv('semelle','cote_semelle_mm')}mm",
        f"            h={gv('semelle','hauteur_mm')}mm",
        f"            {gv('semelle','verdict')}",
        f"{'═'*50}",
        f"  Verdict global : {rs.get('verdict_global','N/A')}",
    ]

    alertes = rs.get("alertes", [])
    if alertes:
        lignes.append(f"\n  Alertes ({len(alertes)}) :")
        for a in alertes:
            lignes.append(f"    ⚠ {a}")

    return "\n".join(lignes)

# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
PAGE_HTML = """<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>IONA — Assistant IA Génie Civil</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{font-family:system-ui,sans-serif;background:#1a1a2e;color:#eee;min-height:100vh}
  .header{background:#0f3460;padding:15px;text-align:center}
  .header h1{color:#e94560;font-size:1.5em}
  .header p{font-size:.8em;color:#aaa}
  .container{max-width:860px;margin:0 auto;padding:15px}
  .tabs{display:flex;gap:5px;margin-bottom:0;flex-wrap:wrap}
  .tab{padding:10px 15px;background:#16213e;border:none;color:#eee;cursor:pointer;border-radius:8px 8px 0 0;font-size:.85em;transition:background .2s}
  .tab.active{background:#0f3460;color:#e94560}
  .panel{background:#16213e;padding:20px;border-radius:0 8px 8px 8px;min-height:300px;display:none}
  .panel.active{display:block}
  .panel h3{color:#e94560;margin-bottom:15px}
  .input-group{display:flex;gap:10px;margin-bottom:12px;flex-wrap:wrap}
  input,select{padding:12px;border-radius:8px;border:1px solid #333;background:#1a1a2e;color:#eee;font-size:.9em;flex:1;min-width:200px}
  button{padding:12px 18px;border-radius:8px;border:none;background:#e94560;color:#fff;cursor:pointer;font-weight:bold;font-size:.9em;transition:background .2s;white-space:nowrap}
  button:hover{background:#c23152}
  button.secondary{background:#0f3460}
  button.secondary:hover{background:#1a4a8a}
  .quick-btns{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
  .quick-btn{background:#0f3460;padding:8px 12px;border-radius:20px;font-size:.8em;border:none;color:#eee;cursor:pointer}
  .quick-btn:hover{background:#1a4a8a}
  .result{background:#0f3460;padding:15px;border-radius:8px;margin-top:12px;white-space:pre-wrap;font-family:monospace;font-size:.82em;line-height:1.5}
  .result.error{border:2px solid #e94560}
  .result.success{border:2px solid #00cc66}
  .result.warning{border:2px solid #f39c12}
  .spinner{display:inline-block;width:16px;height:16px;border:2px solid #fff;border-top-color:transparent;border-radius:50%;animation:spin .6s linear infinite;margin-right:8px;vertical-align:middle}
  @keyframes spin{to{transform:rotate(360deg)}}
  .badge{display:inline-block;padding:2px 8px;border-radius:12px;font-size:.75em;font-weight:bold}
  .badge.vert{background:#1a5c35;color:#00cc66}
  .badge.rouge{background:#5c1a1a;color:#e94560}
  .badge.orange{background:#5c3d1a;color:#f39c12}
  @media(max-width:500px){.header h1{font-size:1.2em}.tab{font-size:.75em;padding:8px 10px}}
</style>
</head>
<body>
<div class="header">
  <h1>⚡ IONA — Assistant IA Génie Civil</h1>
  <p>Projet Compagnon — Bénin · Fait pour le monde</p>
</div>
<div class="container">
  <div class="tabs">
    <button class="tab active" onclick="showTab('quick',this)">Quick Check</button>
    <button class="tab" onclick="showTab('chat',this)">Chat IONA</button>
    <button class="tab" onclick="showTab('projet',this)">Projet complet</button>
    <button class="tab" onclick="showTab('estimation',this)">Estimation</button>
    <button class="tab" onclick="showTab('rag',this)">Documents</button>
  </div>

  <!-- Quick Check -->
  <div id="quick" class="panel active">
    <h3>⚡ Pré-dimensionnement express</h3>
    <div class="quick-btns">
      <button class="quick-btn" onclick="fillQuick('quick poutre 5m 30kN/m')">Poutre 5m</button>
      <button class="quick-btn" onclick="fillQuick('quick poteau 800kN')">Poteau 800kN</button>
      <button class="quick-btn" onclick="fillQuick('quick dalle 4m bureau')">Dalle bureau</button>
      <button class="quick-btn" onclick="fillQuick('quick semelle 500kN 150kPa')">Semelle</button>
      <button class="quick-btn" onclick="fillQuick('quick all 5m')">Aperçu projet</button>
    </div>
    <div class="input-group">
      <input id="quickInput" placeholder="Ex: quick poutre 6m 50kN/m" onkeypress="if(event.key==='Enter')sendQuick()">
      <button onclick="sendQuick()">Calculer</button>
    </div>
    <div id="quickResult"></div>
  </div>

  <!-- Chat -->
  <div id="chat" class="panel">
    <h3>💬 Conversation avec IONA</h3>
    <div id="chatHistory" style="max-height:300px;overflow-y:auto;margin-bottom:12px"></div>
    <div class="input-group">
      <input id="chatInput" placeholder="Posez votre question..." onkeypress="if(event.key==='Enter')sendChat()">
      <button onclick="sendChat()">Envoyer</button>
    </div>
  </div>

  <!-- Projet -->
  <div id="projet" class="panel">
    <h3>🏗️ Projet structurel complet</h3>
    <div class="input-group">
      <select id="projetSelect">
        <option value="R1_bureau">R+1 Bureau — Cotonou</option>
        <option value="R1_habitation">R+1 Habitation standard</option>
        <option value="R2_bureau">R+2 Bureau</option>
      </select>
      <button onclick="sendProjet()">Calculer</button>
      <button class="secondary" onclick="genererRapport()">📄 PDF</button>
    </div>
    <div id="projetResult"></div>
  </div>

  <!-- Estimation -->
  <div id="estimation" class="panel">
    <h3>💰 Estimation financière (FCFA)</h3>
    <div class="input-group">
      <select id="estProjet">
        <option value="R1_bureau">R+1 Bureau</option>
        <option value="R1_habitation">R+1 Habitation</option>
        <option value="R2_bureau">R+2 Bureau</option>
      </select>
      <select id="estVariante">
        <option value="standard">Standard</option>
        <option value="economique">Économique (−15%)</option>
        <option value="premium">Premium (+25%)</option>
      </select>
      <button onclick="sendEstimation()">Estimer</button>
    </div>
    <div id="estimationResult"></div>
  </div>

  <!-- RAG -->
  <div id="rag" class="panel">
    <h3>📚 Recherche documentaire (Eurocodes)</h3>
    <div class="quick-btns">
      <button class="quick-btn" onclick="fillRag('enrobage minimal classe XC3')">Enrobage XC3</button>
      <button class="quick-btn" onclick="fillRag('moment réduit mu limite')">Moment réduit</button>
      <button class="quick-btn" onclick="fillRag('flambement poteau élancement')">Flambement</button>
    </div>
    <div class="input-group">
      <input id="ragInput" placeholder="Question sur les normes EC2..." onkeypress="if(event.key==='Enter')sendRAG()">
      <button onclick="sendRAG()">Rechercher</button>
    </div>
    <div id="ragResult"></div>
  </div>
</div>

<script>
let dernierProjet = null;

function showTab(name, btn) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById(name).classList.add('active');
  btn.classList.add('active');
}

function fillQuick(text) {
  document.getElementById('quickInput').value = text;
  sendQuick();
}
function fillRag(text) {
  document.getElementById('ragInput').value = text;
  sendRAG();
}

function loading(id, msg) {
  document.getElementById(id).innerHTML = '<div class="result"><span class="spinner"></span>' + msg + '</div>';
}

async function sendQuick() {
  const q = document.getElementById('quickInput').value.trim();
  if (!q) return;
  loading('quickResult', 'Calcul en cours...');
  try {
    const r = await fetch('/api/quick?q=' + encodeURIComponent(q));
    const d = await r.json();
    if (d.error) {
      document.getElementById('quickResult').innerHTML = '<div class="result error">❌ ' + d.error + '</div>';
    } else {
      const cls = d.verdict && d.verdict.includes('NON') ? 'error' : d.verdict && d.verdict.includes('PROCHE') ? 'warning' : 'success';
      document.getElementById('quickResult').innerHTML = '<div class="result ' + cls + '">' + d.result + '</div>';
    }
  } catch(e) {
    document.getElementById('quickResult').innerHTML = '<div class="result error">Erreur réseau : ' + e + '</div>';
  }
}

async function sendChat() {
  const q = document.getElementById('chatInput').value.trim();
  if (!q) return;
  const hist = document.getElementById('chatHistory');
  hist.innerHTML += '<div class="result" style="margin-bottom:8px"><b>Vous :</b> ' + q + '</div>';
  document.getElementById('chatInput').value = '';
  hist.innerHTML += '<div class="result" id="chatLoading"><span class="spinner"></span>IONA réfléchit...</div>';
  try {
    const r = await fetch('/api/chat?q=' + encodeURIComponent(q));
    const d = await r.json();
    document.getElementById('chatLoading').outerHTML =
      '<div class="result success" style="margin-bottom:8px"><b>IONA :</b> ' + d.reply + '</div>';
    hist.scrollTop = hist.scrollHeight;
  } catch(e) {
    document.getElementById('chatLoading').outerHTML = '<div class="result error">Erreur : ' + e + '</div>';
  }
}

async function sendProjet() {
  const p = document.getElementById('projetSelect').value;
  loading('projetResult', 'Chaînage structurel en cours...');
  try {
    const r = await fetch('/api/projet?p=' + p);
    const d = await r.json();
    dernierProjet = p;
    const cls = d.verdict_global && d.verdict_global.includes('NON') ? 'error' : 'success';
    document.getElementById('projetResult').innerHTML = '<div class="result ' + cls + '">' + d.result + '</div>';
  } catch(e) {
    document.getElementById('projetResult').innerHTML = '<div class="result error">Erreur : ' + e + '</div>';
  }
}

async function genererRapport() {
  const p = dernierProjet || document.getElementById('projetSelect').value;
  loading('projetResult', 'Génération du rapport PDF...');
  try {
    const r = await fetch('/api/rapport?p=' + p);
    const d = await r.json();
    if (d.chemin) {
      document.getElementById('projetResult').innerHTML =
        '<div class="result success">✅ Rapport généré : ' + d.chemin + '</div>';
    } else {
      document.getElementById('projetResult').innerHTML =
        '<div class="result error">❌ ' + (d.error || 'Erreur inconnue') + '</div>';
    }
  } catch(e) {
    document.getElementById('projetResult').innerHTML = '<div class="result error">Erreur : ' + e + '</div>';
  }
}

async function sendEstimation() {
  const p = document.getElementById('estProjet').value;
  const v = document.getElementById('estVariante').value;
  loading('estimationResult', 'Estimation en cours...');
  try {
    const r = await fetch('/api/estimation?p=' + p + '&variante=' + v);
    const d = await r.json();
    document.getElementById('estimationResult').innerHTML =
      '<div class="result success">' + d.result + '</div>';
  } catch(e) {
    document.getElementById('estimationResult').innerHTML = '<div class="result error">Erreur : ' + e + '</div>';
  }
}

async function sendRAG() {
  const q = document.getElementById('ragInput').value.trim();
  if (!q) return;
  loading('ragResult', 'Recherche dans les documents...');
  try {
    const r = await fetch('/api/rag?q=' + encodeURIComponent(q));
    const d = await r.json();
    if (d.reply) {
      document.getElementById('ragResult').innerHTML =
        '<div class="result success">' + d.reply + '</div>';
    } else {
      document.getElementById('ragResult').innerHTML =
        '<div class="result error">❌ Aucun document pertinent trouvé.<br>Indexez des normes avec !index dans le terminal.</div>';
    }
  } catch(e) {
    document.getElementById('ragResult').innerHTML = '<div class="result error">Erreur : ' + e + '</div>';
  }
}
</script>
</body>
</html>"""

# ---------------------------------------------------------------------------
# Handler HTTP
# ---------------------------------------------------------------------------
class IONAHandler(http.server.SimpleHTTPRequestHandler):

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        # CORS
        if parsed.path == "/":
            self._send_html(PAGE_HTML)
            return

        # ── /api/quick ──────────────────────────────────────────────────────
        if parsed.path == "/api/quick":
            q = params.get("q", [""])[0]
            try:
                from modules.quick_check import quick_check
                r = quick_check(q)
                if r:
                    result  = _fmt_quick(r)
                    verdict = r.get("verdict", r.get("dalle", {}).get("verdict",""))
                    self._send_json({"result": result, "verdict": verdict})
                else:
                    self._send_json({"error": "Syntaxe : quick poutre 5m | quick poteau 800kN | quick dalle 4m | quick semelle 500kN | quick all 5m"})
            except Exception as e:
                self._send_json({"error": str(e)})
            return

        # ── /api/chat ───────────────────────────────────────────────────────
        if parsed.path == "/api/chat":
            q = params.get("q", [""])[0]
            try:
                from modules.conversation import chat
                reply = chat(q)
                self._send_json({"reply": reply})
            except Exception as e:
                self._send_json({"reply": f"Erreur : {e}"})
            return

        # ── /api/projet ─────────────────────────────────────────────────────
        if parsed.path == "/api/projet":
            p = params.get("p", ["R1_bureau"])[0]
            try:
                projets = self._charger_projets()
                if p not in projets:
                    self._send_json({"result": f"Projet '{p}' non trouvé."})
                    return
                from modules.calculs.chaine import chainer_et_calculer
                r = chainer_et_calculer(projets[p])
                if "erreur" in r:
                    self._send_json({"result": f"Erreur : {r['erreur']}"})
                    return
                result = _fmt_projet(r)
                rs     = r.get("rapport_synthese", {})
                self._send_json({
                    "result":         result,
                    "verdict_global": rs.get("verdict_global","N/A"),
                })
            except Exception as e:
                self._send_json({"result": f"Erreur : {e}"})
            return

        # ── /api/rapport ────────────────────────────────────────────────────
        if parsed.path == "/api/rapport":
            p = params.get("p", ["R1_bureau"])[0]
            try:
                projets = self._charger_projets()
                if p not in projets:
                    self._send_json({"error": f"Projet '{p}' non trouvé."})
                    return
                from modules.calculs.chaine import chainer_et_calculer
                from modules.calculs.verifications import verifier_projet
                from modules.rapport.rapport_pdf import generer_rapport_projet
                r     = chainer_et_calculer(projets[p])
                verif = verifier_projet(r)
                chemin = generer_rapport_projet(r, verification=verif, dossier_sortie=str(ROOT))
                self._send_json({"chemin": chemin})
            except Exception as e:
                self._send_json({"error": str(e)})
            return

        # ── /api/estimation ─────────────────────────────────────────────────
        if parsed.path == "/api/estimation":
            p        = params.get("p",        ["R1_bureau"])[0]
            variante = params.get("variante", ["standard"])[0]
            try:
                projets = self._charger_projets()
                if p not in projets:
                    self._send_json({"result": f"Projet '{p}' non trouvé."})
                    return
                from modules.calculs.chaine import chainer_et_calculer
                from modules.estimation import estimer_projet
                r   = chainer_et_calculer(projets[p])
                est = estimer_projet(r, variante=variante)
                if hasattr(est, "to_dict"):
                    est = est.to_dict()
                e   = est.get("couts", {})
                dev = e.get("devise", "FCFA")
                lignes = [
                    f"ESTIMATION {variante.upper()} — {dev}",
                    "─"*40,
                    f"  Béton        : {e.get('beton',{}).get('cout',0):>15,.0f} {dev}",
                    f"  Acier        : {e.get('acier',{}).get('cout',0):>15,.0f} {dev}",
                    f"  Coffrage     : {e.get('coffrage',{}).get('cout',0):>15,.0f} {dev}",
                    "─"*40,
                    f"  Matériaux    : {e.get('sous_total_materiaux',0):>15,.0f} {dev}",
                    f"  Main d'œuvre : {e.get('main_oeuvre',0):>15,.0f} {dev}",
                    f"  Transport    : {e.get('transport',0):>15,.0f} {dev}",
                    f"  Divers       : {e.get('divers',0):>15,.0f} {dev}",
                    "─"*40,
                    f"  Total HT     : {e.get('total_ht',0):>15,.0f} {dev}",
                    f"  TVA 18%      : {e.get('tva',0):>15,.0f} {dev}",
                    f"  TOTAL TTC    : {e.get('total_ttc',0):>15,.0f} {dev}",
                ]
                alertes = est.get("alertes", [])
                if alertes:
                    lignes += ["─"*40, "  Alertes :"]
                    for a in alertes:
                        lignes.append(f"  ⚠ {a}")
                self._send_json({"result": "\n".join(lignes)})
            except Exception as e:
                self._send_json({"result": f"Erreur : {e}"})
            return

        # ── /api/rag ────────────────────────────────────────────────────────
        if parsed.path == "/api/rag":
            q = params.get("q", [""])[0]
            try:
                from modules.rag.moteur import repondre_avec_rag
                r = repondre_avec_rag(q)
                if r.get("nb_passages", 0) > 0:
                    self._send_json({"reply": r["reponse"], "confiance": r.get("confiance_rag")})
                else:
                    self._send_json({"reply": "", "error": "Aucun document pertinent"})
            except Exception as e:
                self._send_json({"reply": f"Erreur : {e}"})
            return

        # Fichier statique
        path = ROOT / parsed.path.lstrip("/")
        if path.exists() and path.is_file():
            self._send_file(path)
        else:
            self._send_html(PAGE_HTML)

    # ── Helpers ─────────────────────────────────────────────────────────────
    def _charger_projets(self) -> dict:
        projets_path = ROOT / "data" / "projet_types.json"
        with open(projets_path, encoding="utf-8") as f:
            return json.load(f)

    def _send_html(self, content: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(content.encode("utf-8"))

    def _send_json(self, data: dict) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))

    def _send_file(self, path: Path) -> None:
        self.send_response(200)
        ext = path.suffix.lower()
        ct  = {"css": "text/css", "js": "application/javascript",
               "png": "image/png", "jpg": "image/jpeg"}.get(ext.lstrip("."), "text/plain")
        self.send_header("Content-Type", ct)
        self.end_headers()
        self.wfile.write(path.read_bytes())

    def log_message(self, fmt, *args):
        pass  # Silencieux


# ---------------------------------------------------------------------------
# Lancement
# ---------------------------------------------------------------------------
def lancer_serveur(port: int = PORT, ouvrir_navigateur: bool = False) -> None:
    server = http.server.HTTPServer(("0.0.0.0", port), IONAHandler)
    print(f"\n{'═'*50}")
    print(f"  IONA Web — http://localhost:{port}")
    print(f"  Réseau local — http://0.0.0.0:{port}")
    print(f"{'═'*50}\n")

    if ouvrir_navigateur:
        import webbrowser, threading
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{port}")).start()
        # ← NE PAS faire print(url) ici

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nIONA Web : Arrêt.")
        server.shutdown()


if __name__ == "__main__":
    lancer_serveur(ouvrir_navigateur=True)