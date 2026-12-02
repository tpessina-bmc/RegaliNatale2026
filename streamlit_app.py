import streamlit as st
import gspread
import os
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

# Importa la libreria per il lettore USB ACR1252 (attiva quando gira su PC)
try:
    from smartcard.System import readers
    from smartcard.util import toHexString
    NFC_DISPONIBILE = True
except ImportError:
    NFC_DISPONIBILE = False

st.set_page_config(page_title="Consegna Panettoni", page_icon="🎄", layout="centered")

# 1. PIN DI SICUREZZA
PIN_SEGRETO = "2026"
if "autenticato" not in st.session_state:
    st.session_state.autenticato = False

if st.query_params.get("pin") == PIN_SEGRETO:
    st.session_state.autenticato = True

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

# 2. CONNESSIONE AL GOOGLE SHEET (Funziona sia su Streamlit Cloud sia su PC con credenziali.json)
@st.cache_resource
def get_worksheet():
    if os.path.exists("credenziali.json"):
        gc = gspread.service_account(filename="credenziali.json")
    elif "GOOGLE_JSON" in st.secrets:
        gc = gspread.service_account_from_dict(json.loads(st.secrets["GOOGLE_JSON"]))
    else:
        gc = gspread.service_account_from_dict(dict(st.secrets["gcp_service_account"]))
        
    sh = gc.open("Consegna_Panettoni_2026")
    worksheet = sh.sheet1
    
    if not worksheet.row_values(1):
        worksheet.append_row(["ID_Controllo", "UID_Badge", "Matricola_o_Nome", "Esito", "Orario"])
    return worksheet

sheet = get_worksheet()

# 3. FUNZIONE CHE CONTROLLA E SCRIVE SEMPRE SUL FOGLIO (SIA OK CHE KO)
def verifica_e_registra(uid_badge, matricola_o_nome):
    ora_attuale = datetime.now(ZoneInfo("Europe/Rome")).strftime("%H:%M:%S")
    
    # Se nella casella è stato passato "UID|MATRICOLA" (es. "62C99437|00000443") dal ponte USB o dallo scanner
    if uid_badge == "MANUALE" and "|" in matricola_o_nome:
        uid_badge, matricola_o_nome = matricola_o_nome.split("|", 1)

    if uid_badge == "MANUALE":
        testo = matricola_o_nome.strip().upper()
        if testo.isdigit():
            id_controllo = testo.zfill(8)
        else:
            id_controllo = " ".join(sorted(testo.split()))
        etichetta_display = id_controllo
    else:
        id_controllo = matricola_o_nome if matricola_o_nome not in ["N/D", "SOLO_UID", ""] else uid_badge
        etichetta_display = f"Matricola: {matricola_o_nome} (Badge: {uid_badge})"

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
        # --- GIÀ RITIRATO -> REGISTRA TENTATIVO "KO" SUL FOGLIO ---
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
        # --- PRIMO RITIRO -> REGISTRA "OK" SUL FOGLIO ---
        esito = "OK"
        sheet.append_row([id_controllo, uid_badge, matricola_o_nome, esito, ora_attuale])
        totale_ok += 1
        
        st.session_state.ultimo_esito = {
            "ok": True,
            "display": etichetta_display,
            "ora": ora_attuale,
            "totale": totale_ok
        }

# 4. FUNZIONE CHE LEGGE UID + MATRICOLA (00000443) DAI BLOCCHI 4 E 5 COL LETTORE ACR1252
def estrai_matricola_ndef(raw_bytes):
    """Estrae in modo pulito la matricola 00000443 dal record NDEF (dopo 0x65 0x6E 'en' fino a 0xFE)"""
    if 0xFE in raw_bytes:
        raw_bytes = raw_bytes[:raw_bytes.index(0xFE)]
    for i in range(len(raw_bytes) - 1):
        if raw_bytes[i] == 0x65 and raw_bytes[i+1] == 0x6E:
            byte_matricola = raw_bytes[i+2:]
            return "".join(chr(b) for b in byte_matricola if 32 <= b <= 126).strip()
    return "".join(chr(b) for b in raw_bytes[7:] if 48 <= b <= 90).strip()

def leggi_badge_acr():
    if not NFC_DISPONIBILE:
        return None
    try:
        lista = readers()
        if not lista:
            return None
        conn = lista[0].createConnection()
        conn.connect()
        
        # A. Legge l'UID fisico (es. 62C99437)
        data_uid, sw1, sw2 = conn.transmit([0xFF, 0xCA, 0x00, 0x00, 0x00])
        if sw1 != 0x90:
            return None
        uid = toHexString(data_uid).replace(" ", "")
        
        # B. Sblocca il Blocco 4 e 5 (Settore 1) e legge la matricola 00000443
        matricola = "N/D"
        chiavi = [
            [0xD3, 0xF7, 0xD3, 0xF7, 0xD3, 0xF7], # Chiave pubblica NDEF
            [0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF], # Chiave default Mifare
        ]
        
        for chiave in chiavi:
            conn.transmit([0xFF, 0x82, 0x00, 0x00, 0x06] + chiave)
            _, s1, _ = conn.transmit([0xFF, 0x86, 0x00, 0x00, 0x05, 0x01, 0x00, 4, 0x60, 0x00])
            if s1 != 0x90:
                _, s1, _ = conn.transmit([0xFF, 0x86, 0x00, 0x00, 0x05, 0x01, 0x00, 4, 0x61, 0x00])
                
            if s1 == 0x90:
                b4, s_b4, _ = conn.transmit([0xFF, 0xB0, 0x00, 4, 0x10])
                b5, s_b5, _ = conn.transmit([0xFF, 0xB0, 0x00, 5, 0x10])
                if s_b4 == 0x90 and s_b5 == 0x90:
                    estr = estrai_matricola_ndef(b4 + b5)
                    if estr:
                        matricola = estr
                        break
                        
        return {"uid": uid, "matricola": matricola}
    except Exception:
        return None

# Ricezione da URL (se arriva dallo scanner mobile)
if "badge" in st.query_params:
    valore_nfc = st.query_params.get("badge")
    st.query_params.clear()
    st.query_params["pin"] = PIN_SEGRETO
    if valore_nfc:
        verifica_e_registra("MANUALE", valore_nfc)

# 5. INTERFACCIA PRINCIPALE
st.title("🎄 Consegna Panettoni")

modalita_auto = st.toggle("📡 Ascolto Automatico Lettore Badge USB (ACR1252)", value=NFC_DISPONIBILE)
if modalita_auto and NFC_DISPONIBILE:
    st.info("🟢 **Lettore USB ACR1252 Attivo:** Appoggia il badge sul lettore (legge UID + Matricola 00000443).")

# Form Manuale (o per Ponte Tastiera USB su Streamlit Cloud)
with st.form(key="form_manuale", clear_on_submit=True):
    valore_manuale = st.text_input("Senza Badge? Scrivi Matricola o Cognome e Nome:", placeholder="Es. 00000443 oppure ROSSI MARIO")
    submit_manuale = st.form_submit_button("✅ VERIFICA E REGISTRA", use_container_width=True, type="primary")

if submit_manuale and len(valore_manuale.strip()) >= 1:
    verifica_e_registra("MANUALE", valore_manuale.strip().upper())

# 6. VISUALIZZAZIONE SEMAFORO VERDE (OK) / ROSSO (KO)
if "ultimo_esito" in st.session_state:
    esito = st.session_state.ultimo_esito
    if esito["ok"]:
        st.markdown(f"""
        <div style="background-color: #2e7d32; color: white; padding: 25px; border-radius: 12px; text-align: center; margin-top: 15px;">
            <h1 style="margin:0; color: white;">✅ ESITO: OK (CONSEGNARE)</h1>
            <h2 style="margin: 10px 0; color: #e8f5e9;">{esito['display']}</h2>
            <p style="font-size: 18px; margin:0;">Registrato alle ore <b>{esito['ora']}</b> — Panettoni consegnati: <b>{esito['totale']} / 400</b></p>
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

# 7. CICLO DI ASCOLTO CONTINUO DEL LETTORE ACR1252 (Quando gira su PC)
if modalita_auto and NFC_DISPONIBILE:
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
