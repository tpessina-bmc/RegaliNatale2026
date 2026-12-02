import streamlit as st
import streamlit.components.v1 as components
import gspread
import json
from datetime import datetime
from zoneinfo import ZoneInfo

st.set_page_config(page_title="Consegna Panettoni", page_icon="🎄", layout="centered")

# 1. PIN DI SICUREZZA ADDETTI
PIN_SEGRETO = "2026"
if "autenticato" not in st.session_state:
    st.session_state.autenticato = False

if not st.session_state.autenticato:
    st.title("🔒 Accesso Postazione Panettoni")
    with st.form("login_form"):
        pin_inserito = st.text_input("Inserisci il PIN addetti:", type="password")
        if st.form_submit_button("Sblocca Postazione", use_container_width=True, type="primary"):
            if pin_inserito == PIN_SEGRETO:
                st.session_state.autenticato = True
                st.rerun()
            else:
                st.error("❌ PIN errato!")
    st.stop()

# 2. CONNESSIONE AL GOOGLE SHEET
@st.cache_resource
def get_worksheet():
    if "GOOGLE_JSON" in st.secrets:
        creds_dict = json.loads(st.secrets["GOOGLE_JSON"])
    else:
        creds_dict = dict(st.secrets["gcp_service_account"])
        
    gc = gspread.service_account_from_dict(creds_dict)
    sh = gc.open("Consegna_Panettoni_2026")
    worksheet = sh.sheet1
    
    if not worksheet.row_values(1):
        worksheet.append_row(["ID_Controllo", "UID_Badge", "Matricola_o_Nome", "Esito", "Orario"])
    return worksheet

try:
    sheet = get_worksheet()
except Exception as e:
    st.error(f"⚠️ Errore connessione a Google Sheet: {repr(e)}")
    st.stop()

# 3. FUNZIONE CHE CONTROLLA E SCRIVE SUL FOGLIO GOOGLE (SIA OK CHE KO)
def normalizza_input(valore):
    testo = valore.strip().upper()
    if "|" in testo:
        uid_letto, mat_letta = testo.split("|", 1)
    else:
        uid_letto, mat_letta = "MANUALE", testo

    if mat_letta.startswith("EN") and mat_letta[2:].isdigit():
        mat_letta = mat_letta[2:]
        
    if mat_letta.isdigit():
        mat_norm = mat_letta.zfill(8)
        return mat_norm, uid_letto if uid_letto != "MANUALE" else "MATRICOLA", mat_norm
    elif mat_letta == "N/D" and uid_letto != "MANUALE":
        return uid_letto, uid_letto, "SOLO_UID"
    else:
        nome_norm = " ".join(sorted(mat_letta.split()))
        return nome_norm, "MANUALE", mat_letta

def verifica_e_registra(valore_letto):
    ora_attuale = datetime.now(ZoneInfo("Europe/Rome")).strftime("%H:%M:%S")
    id_controllo, uid_colonna, mat_colonna = normalizza_input(valore_letto)
    
    if uid_colonna not in ["MANUALE", "MATRICOLA"]:
        etichetta_display = f"Matricola: {mat_colonna} (Badge: {uid_colonna})"
    else:
        etichetta_display = id_controllo
        
    tutte_le_righe = sheet.get_all_values()
    
    primo_ritiro_ok = None
    totale_ok = 0
    
    for riga in tutte_le_righe[1:]:
        if len(riga) >= 4:
            if riga[3] == "OK":
                totale_ok += 1
            if (riga[0] == id_controllo or (uid_colonna not in ["MANUALE", "MATRICOLA"] and riga[1] == uid_colonna)) and riga[3] == "OK":
                if not primo_ritiro_ok:
                    primo_ritiro_ok = riga

    if primo_ritiro_ok:
        esito = "KO"
        sheet.append_row([id_controllo, uid_colonna, mat_colonna, esito, ora_attuale])
        ora_primo_ritiro = primo_ritiro_ok[4] if len(primo_ritiro_ok) > 4 else "precedentemente"
        st.session_state.ultimo_esito = {
            "ok": False,
            "display": etichetta_display,
            "ora_precedente": ora_primo_ritiro,
            "ora_ko": ora_attuale
        }
    else:
        esito = "OK"
        sheet.append_row([id_controllo, uid_colonna, mat_colonna, esito, ora_attuale])
        totale_ok += 1
        st.session_state.ultimo_esito = {
            "ok": True,
            "display": etichetta_display,
            "ora": ora_attuale,
            "totale": totale_ok
        }

# 4. INTERFACCIA CON PULSANTE NFC SBLOCCATO (st.html + components.html bridge)
st.title("🎄 Consegna Panettoni")

# A) Disegna il pulsante nella pagina principale (fuori dall'iframe)
st.html("""
<div style="text-align: center; margin-bottom: 10px;">
  <button id="btnNfcMain" style="background:#1976d2; color:white; border:none; padding:16px; width:100%; border-radius:10px; font-size:18px; font-weight:bold; cursor:pointer; box-shadow: 0 3px 6px rgba(0,0,0,0.15);">
    📲 ATTIVA LETTORE NFC DEL TELEFONO
  </button>
  <p id="statoNfcMain" style="font-size:13px; color:#555; margin:6px 0 0 0;">
    Su Android (Chrome): tocca il bottone blu e poi appoggia i badge dietro al telefono.
  </p>
</div>
""")

# B) Inietta il codice Javascript nella finestra principale (window.parent) per aggirare il blocco di st.html
components.html("""
<script>
const parentDoc = window.parent.document;
const parentWin = window.parent;
const btn = parentDoc.getElementById('btnNfcMain');
const status = parentDoc.getElementById('statoNfcMain');

if (btn) {
  btn.onclick = async function() {
    if (!('NDEFReader' in parentWin)) {
      alert("⚠️ Il Web NFC richiede Android con il browser Google Chrome! (Se sei su Chrome, verifica che l'indirizzo inizi con https://)");
      return;
    }
    try {
      const ndef = new parentWin.NDEFReader();
      await ndef.scan();
      btn.style.background = "#2e7d32";
      btn.style.border = "3px dashed #a5d6a7";
      btn.innerText = "🟢 NFC ATTIVO: AVVICINA IL BADGE";
      status.innerText = "Sensore pronto! Appoggia il badge sul retro del telefono...";
      
      ndef.onreading = event => {
        let uid = event.serialNumber ? event.serialNumber.replace(/:/g, '').toUpperCase() : "BADGE";
        let matricola = "N/D";
        
        if (event.message && event.message.records) {
          for (const record of event.message.records) {
            if (record.recordType === "text") {
              const decoder = new TextDecoder(record.encoding || "utf-8");
              matricola = decoder.decode(record.data);
            }
          }
        }
        
        let valoreCompleto = uid + "|" + matricola;
        status.innerText = "✅ Letto: " + valoreCompleto + " (Registrazione in corso...)";
        
        // Compila la casella di testo di Streamlit e preme il bottone di invio!
        const inputEl = parentDoc.querySelector('input[aria-label="Badge o Nominativo:"]');
        if (inputEl) {
          const nativeSetter = Object.getOwnPropertyDescriptor(parentWin.HTMLInputElement.prototype, "value").set;
          nativeSetter.call(inputEl, valoreCompleto);
          inputEl.dispatchEvent(new Event('input', { bubbles: true }));
          inputEl.dispatchEvent(new Event('change', { bubbles: true }));
          
          setTimeout(() => {
            const submitBtn = parentDoc.querySelector('button[kind="primaryFormSubmit"]');
            if (submitBtn) submitBtn.click();
          }, 150);
        }
      };
    } catch (err) {
      alert("Errore attivazione NFC: " + err);
    }
  };
}
</script>
""", height=0)

# 5. FORM PER INSERIMENTO AUTOMATICO (DA NFC) O MANUALE (NOME / MATRICOLA)
with st.form(key="form_principale", clear_on_submit=True):
    valore_input = st.text_input(
        "Badge o Nominativo:",
        placeholder="Passa il badge oppure scrivi 443 o ROSSI MARIO"
    )
    submit_btn = st.form_submit_button("✅ VERIFICA E REGISTRA", use_container_width=True, type="primary")

if submit_btn and len(valore_input.strip()) >= 1:
    with st.spinner("Controllo in corso..."):
        verifica_e_registra(valore_input)

# 6. SEMAFORO VERDE (OK) / ROSSO (KO)
if "ultimo_esito" in st.session_state:
    esito = st.session_state.ultimo_esito
    if esito["ok"]:
        st.markdown(f"""
        <div style="background-color: #2e7d32; color: white; padding: 25px; border-radius: 12px; text-align: center; margin-top: 15px;">
            <h1 style="margin:0; color: white;">✅ ESITO: OK (CONSEGNARE)</h1>
            <h2 style="margin: 10px 0; color: #e8f5e9;">{esito['display']}</h2>
            <p style="font-size: 18px; margin:0;">Registrato alle ore <b>{esito['ora']}</b></p>
            <hr style="border-color: rgba(255,255,255,0.3);">
            <p style="font-size: 18px; margin:0;">🎁 Totale Consegnati: <b>{esito['totale']} / 400</b></p>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div style="background-color: #c62828; color: white; padding: 25px; border-radius: 12px; text-align: center; margin-top: 15px;">
            <h1 style="margin:0; color: white;">❌ ESITO: KO (GIÀ RITIRATO!)</h1>
            <h2 style="margin: 10px 0; color: #ffebee;">{esito['display']}</h2>
            <p style="font-size: 18px; margin:0;">Aveva già ritirato alle ore <b>{esito['ora_precedente']}</b></p>
            <p style="font-size: 14px; margin-top:8px; color: #ffcdd2;"><i>(Tentativo KO registrato alle {esito['ora_ko']})</i></p>
        </div>
        """, unsafe_allow_html=True)
