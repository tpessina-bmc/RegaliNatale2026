import streamlit as st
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

# 2. CONNESSIONE AL GOOGLE SHEET DA STREAMLIT CLOUD
@st.cache_resource
def get_worksheet():
    # Accetta sia il JSON incollato intero come testo in GOOGLE_JSON, sia il formato TOML [gcp_service_account]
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
    # Se nella stringa c'è scritto "en00000443" (alcuni lettori NFC Android leggono anche il prefisso "en"), lo pulisce!
    if testo.startswith("EN") and testo[2:].isdigit():
        testo = testo[2:]
    # Se è un numero di matricola (es. "443" o "00000443"), lo porta sempre a 8 cifre ("00000443")
    if testo.isdigit():
        return testo.zfill(8), "BADGE/MATRICOLA"
    # Se è un Nome e Cognome, ordina le parole ("Mario Rossi" == "Rossi Mario")
    return " ".join(sorted(testo.split())), "MANUALE"

def verifica_e_registra(valore_letto):
    ora_attuale = datetime.now(ZoneInfo("Europe/Rome")).strftime("%H:%M:%S")
    id_controllo, tipo = normalizza_input(valore_letto)
    testo_originale = valore_letto.strip().upper()
    
    tutte_le_righe = sheet.get_all_values()
    
    primo_ritiro_ok = None
    totale_ok = 0
    
    for riga in tutte_le_righe[1:]:
        if len(riga) >= 4:
            if riga[3] == "OK":
                totale_ok += 1
            if riga[0] == id_controllo and riga[3] == "OK":
                if not primo_ritiro_ok:
                    primo_ritiro_ok = riga

    if primo_ritiro_ok:
        esito = "KO"
        sheet.append_row([id_controllo, tipo, testo_originale, esito, ora_attuale])
        ora_primo_ritiro = primo_ritiro_ok[4] if len(primo_ritiro_ok) > 4 else "precedentemente"
        st.session_state.ultimo_esito = {
            "ok": False,
            "display": id_controllo,
            "ora_precedente": ora_primo_ritiro,
            "ora_ko": ora_attuale
        }
    else:
        esito = "OK"
        sheet.append_row([id_controllo, tipo, testo_originale, esito, ora_attuale])
        totale_ok += 1
        st.session_state.ultimo_esito = {
            "ok": True,
            "display": id_controllo,
            "ora": ora_attuale,
            "totale": totale_ok
        }

# 4. INTERFACCIA SMARTPHONE / TABLET
st.title("🎄 Consegna Panettoni")

with st.form(key="form_principale", clear_on_submit=True):
    valore_input = st.text_input(
        "Tocca qui e passa il Badge (con Tastiera NFC) oppure scrivi Matricola / Nome:",
        placeholder="Es. 00000443 oppure ROSSI MARIO"
    )
    submit_btn = st.form_submit_button("✅ VERIFICA E REGISTRA", use_container_width=True, type="primary")

if submit_btn and len(valore_input.strip()) >= 1:
    with st.spinner("Verifica in corso..."):
        verifica_e_registra(valore_input)

# 5. SEMAFORO VERDE (OK) / ROSSO (KO)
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
