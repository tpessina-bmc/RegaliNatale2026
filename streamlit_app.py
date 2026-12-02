import streamlit as st
import gspread
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

# Supporto opzionale per il lettore USB ACR1252 (attivo solo quando usi il tuo PC Windows)
try:
    from smartcard.System import readers
    from smartcard.util import toHexString
    NFC_USB_DISPONIBILE = True
except ImportError:
    NFC_USB_DISPONIBILE = False

st.set_page_config(page_title="Consegna Panettoni", page_icon="🎄", layout="centered")

# 1. GESTIONE PIN E PARAMETRI IN ARRIVO DA ANDROID NFC
PIN_SEGRETO = "2026"
if "autenticato" not in st.session_state:
    st.session_state.autenticato = False

# Se il telefono Android rimanda i dati del badge tramite URL, mantiene il login attivo
if st.query_params.get("pin") == PIN_SEGRETO:
    st.session_state.autenticato = True

if not st.session_state.autenticato:
    st.title("🔒 Accesso Postazione Panettoni")
    with st.form("login_form"):
        pin_inserito = st.text_input("Inserisci il PIN addetti:", type="password")
        if st.form_submit_button("Sblocca Postazione", use_container_width=True):
            if pin_inserito == PIN_SEGRETO:
                st.session_state.autenticato = True
                st.rerun()
            else:
                st.error("❌ PIN errato!")
    st.stop()

# 2. CONNESSIONE AL GOOGLE SHEET
@st.cache_resource
def get_worksheet():
    if os.path.exists("credenziali.json"):
        gc = gspread.service_account(filename="credenziali.json")
    else:
        gc = gspread.service_account_from_dict(st.secrets["gcp_service_account"])
    sh = gc.open("Consegna_Panettoni_2026")
    worksheet = sh.sheet1
    
    if not worksheet.row_values(1):
        worksheet.append_row(["ID_Controllo", "UID_Badge", "Matricola_o_Nome", "Esito", "Orario"])
    return worksheet

sheet = get_worksheet()

# 3. FUNZIONE CHE CONTROLLA E SCRIVE SUL FOGLIO GOOGLE (SIA OK CHE KO)
def normalizza_matricola_o_nome(valore):
    testo = valore.strip().upper()
    # Se è un numero di matricola (es. "00000443" o "443"), lo formatta sempre a 8 cifre ("00000443")
    if testo.isdigit():
        return testo.zfill(8)
    # Se è un nome e cognome, ordina le parole ("Mario Rossi" == "Rossi Mario")
    return " ".join(sorted(testo.split()))

def verifica_e_registra(uid_badge, matricola_o_nome):
    ora_attuale = datetime.now(ZoneInfo("Europe/Rome")).strftime("%H:%M:%S")
    uid_badge = uid_badge.strip().upper()
    
    if uid_badge == "MANUALE":
        id_controllo = normalizza_matricola_o_nome(matricola_o_nome)
        etichetta_display = id_controllo
    else:
        mat_norm = normalizza_matricola_o_nome(matricola_o_nome) if matricola_o_nome not in ["N/D", ""] else "N/D"
        id_controllo = mat_norm if mat_norm != "N/D" else uid_badge
        etichetta_display = f"Matricola: {mat_norm} (Badge: {uid_badge})"
        matricola_o_nome = mat_norm

    tutte_le_righe = sheet.get_all_values()
    
    primo_ritiro_ok = None
    totale_ok = 0
    
    for riga in tutte_le_righe[1:]:
        if len(riga) >= 4:
            if riga[3] == "OK":
                totale_ok += 1
            if (riga[0] == id_controllo or (uid_badge != "MANUALE" and riga[1] == uid_badge)) and riga[3] == "OK":
                if not primo_ritiro_ok:
                    primo_ritiro_ok = riga

    if primo_ritiro_ok:
        esito = "KO"
        sheet.append_row([id_controllo, uid_badge, matricola_o_nome, esito, ora_attuale])
        ora_primo_ritiro = primo_ritiro_ok[4] if len(primo_ritiro_ok) > 4 else "precedentemente"
        st.session_state.ultimo_esito = {
            "ok": False,
            "display": etichetta_display,
            "ora_precedente": ora_primo_ritiro,
            "ora_ko": ora_attuale
        }
    else:
        esito = "OK"
        sheet.append_row([id_controllo, uid_badge, matricola_o_nome, esito, ora_attuale])
        totale_ok += 1
        st.session_state.ultimo_esito = {
            "ok": True,
            "display": etichetta_display,
            "ora": ora_attuale,
            "totale": totale_ok
        }

# 4. RICEZIONE AUTOMATICA SE ARRIVA UNA SCANSIONE NFC DAL TELEFONO ANDROID
if "nfc_uid" in st.query_params or "nfc_mat" in st.query_params:
    uid_tel = st.query_params.get("nfc_uid", "MANUALE").replace(":", "").upper()
    mat_tel = st.query_params.get("nfc_mat", "N/D")
    st.query_params.clear()
    verifica_e_registra(uid_tel, mat_tel)

# 5. INTERFACCIA PRINCIPALE
st.title("🎄 Consegna Panettoni")

# Casella principale: funziona per Nome, per Matricola e per Scanner/Tastiere NFC Android!
with st.form(key="form_principale", clear_on_submit=True):
    valore_input = st.text_input(
        "Passa il Badge oppure scrivi Matricola / Cognome e Nome:",
        placeholder="Es. 00000443 oppure ROSSI MARIO"
    )
    submit_btn = st.form_submit_button("✅ VERIFICA E REGISTRA", use_container_width=True, type="primary")

if submit_btn and len(valore_input.strip()) >= 1:
    verifica_e_registra("MANUALE", valore_input)

# 6. SEMAFORO VERDE (OK) / ROSSO (KO)
if "ultimo_esito" in st.session_state:
    esito = st.session_state.ultimo_esito
    if esito["ok"]:
        st.markdown(f"""
        <div style="background-color: #2e7d32; color: white; padding: 25px; border-radius: 12px; text-align: center; margin-top: 15px;">
            <h1 style="margin:0; color: white;">✅ ESITO: OK (CONSEGNARE)</h1>
            <h2 style="margin: 10px 0; color: #e8f5e9;">{esito['display']}</h2>
            <p style="font-size: 18px; margin:0;">Registrato alle ore <b>{esito['ora']}</b> — Totale OK: <b>{esito['totale']} / 400</b></p>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div style="background-color: #c62828; color: white; padding: 25px; border-radius: 12px; text-align: center; margin-top: 15px;">
            <h1 style="margin:0; color: white;">❌ ESITO: KO (GIÀ RITIRATO!)</h1>
            <h2 style="margin: 10px 0; color: #ffebee;">{esito['display']}</h2>
            <p style="font-size: 18px; margin:0;">Aveva già ritirato alle ore <b>{esito['ora_precedente']}</b></p>
            <p style="font-size: 14px; margin-top:8px; color: #ffcdd2;"><i>(Tentativo KO registrato sul foglio alle {esito['ora_ko']})</i></p>
        </div>
        """, unsafe_allow_html=True)

# 7. SE SEI SUL PC LOCALE CON IL LETTORE USB ACR1252 COLLEGATO
if NFC_USB_DISPONIBILE:
    st.divider()
    modalita_usb = st.toggle("💻 Ascolto Automatico Lettore USB (ACR1252 su PC)", value=True)
    if modalita_usb:
        def estrai_matricola_ndef(raw_bytes):
            if 0xFE in raw_bytes:
                raw_bytes = raw_bytes[:raw_bytes.index(0xFE)]
            for i in range(len(raw_bytes) - 1):
                if raw_bytes[i] == 0x65 and raw_bytes[i+1] == 0x6E:
                    return "".join(chr(b) for b in raw_bytes[i+2:] if 32 <= b <= 126).strip()
            return "N/D"

        def leggi_badge_acr():
            try:
                lista = readers()
                if not lista: return None
                conn = lista[0].createConnection()
                conn.connect()
                data_uid, sw1, _ = conn.transmit([0xFF, 0xCA, 0x00, 0x00, 0x00])
                if sw1 != 0x90: return None
                uid = toHexString(data_uid).replace(" ", "")
                matricola = "N/D"
                for chiave in [[0xD3, 0xF7, 0xD3, 0xF7, 0xD3, 0xF7], [0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF]]:
                    conn.transmit([0xFF, 0x82, 0x00, 0x00, 0x06] + chiave)
                    _, s1, _ = conn.transmit([0xFF, 0x86, 0x00, 0x00, 0x05, 0x01, 0x00, 4, 0x60, 0x00])
                    if s1 != 0x90:
                        _, s1, _ = conn.transmit([0xFF, 0x86, 0x00, 0x00, 0x05, 0x01, 0x00, 4, 0x61, 0x00])
                    if s1 == 0x90:
                        b4, s_b4, _ = conn.transmit([0xFF, 0xB0, 0x00, 4, 0x10])
                        b5, s_b5, _ = conn.transmit([0xFF, 0xB0, 0x00, 5, 0x10])
                        if s_b4 == 0x90 and s_b5 == 0x90:
                            matricola = estrai_matricola_ndef(b4 + b5)
                            break
                return {"uid": uid, "matricola": matricola}
            except Exception:
                return None

        if "ultimo_uid_letto" not in st.session_state:
            st.session_state.ultimo_uid_letto = None
        dati_badge = leggi_badge_acr()
        if dati_badge and dati_badge["uid"] != st.session_state.ultimo_uid_letto:
            st.session_state.ultimo_uid_letto = dati_badge["uid"]
            verifica_e_registra(dati_badge["uid"], dati_badge["matricola"])
            st.rerun()
        elif not dati_badge:
            st.session_state.ultimo_uid_letto = None
        time.sleep(0.4)
        st.rerun()
