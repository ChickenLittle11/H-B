# Jarvis — Assistente Personale Vocale & WhatsApp (Costo 0€)

Jarvis è un assistente personale modulare basato su **Google Gemini**, progettato per funzionare **24/7 nel cloud gratuitamente** (a PC spento!) e comunicare con te su **WhatsApp** (testo, vocali e Android Auto mentre guidi).

## Cosa sa già fare
- **Promemoria intelligenti multipli:** gli dici *"Jarvis, ricordami oggi di studiare e stasera di andare in palestra"* e crea due promemoria separati agli orari giusti.
- **Comprensione messaggi vocali nativa:** sia da WhatsApp sia dal microfono della chat web.
- **Memoria delle abitudini:** se gli dici *"di solito vado in palestra alle 20"*, se lo ricorda per le volte successive.
- **Architettura a plugin ("le N cose"):** per aggiungere meteo, lista spesa, calendario o altro basta creare un modulo in `jarvis/tools/` e registrarlo in `jarvis/tools/__init__.py`.
- **Cloud-ready a costo 0€:** SQLite automatico in locale per test rapidi, PostgreSQL automatico nel cloud (Neon/Supabase) + endpoint `/api/cron/tick` per `cron-job.org`.

---

## Passo 1 — Ottieni la chiave gratuita Gemini (dal PC, 1 minuto)
1. Apri [Google AI Studio — API Keys](https://aistudio.google.com/apikey) con il tuo account Google.
2. Clicca **"Create API key"** (piano gratuito, nessuna carta di credito).
3. Copia la chiave (inizia con `AIza...`).

---

## Passo 2 — Prova subito Jarvis dal PC (2 minuti)
1. Copia `.env.example` in `.env` e incolla la tua chiave in `GEMINI_API_KEY=...`.
2. Lancia lo script:
   ```powershell
   .\run.ps1
   ```
3. Apri nel browser `http://localhost:8000` e prova a scrivergli o cliccare il microfono 🎤:
   > *"Jarvis, ricordami tra 1 minuto di bere acqua e stasera di andare in palestra"*

---

## Passo 3 — Mettilo online 24/7 a Costo 0€ (PC spento!)

### 3.1 Carica il progetto su GitHub (repository privato, gratis)
Crea un repository **privato** su [github.com](https://github.com) chiamato `jarvis` e carica questa cartella.
*(Non caricare mai il file `.env` — è già escluso da `.gitignore`.)*

### 3.2 Database PostgreSQL gratuito (Neon, nessuna carta)
1. Crea un account gratuito su [neon.tech](https://neon.tech) → **New Project** (`jarvis`).
2. Copia la **Connection String** (es. `postgresql://user:pass@ep-....neon.tech/neondb?sslmode=require`).

### 3.3 Server gratuito su Render (nessuna carta)
1. Vai su [render.com](https://render.com) → **New +** → **Web Service** → collega il tuo repo privato `jarvis` (rileva automaticamente il `Dockerfile`).
2. Scegli il piano **Free**.
3. Nella sezione **Environment Variables** aggiungi:
   - `GEMINI_API_KEY` = la tua chiave Gemini
   - `DATABASE_URL` = la Connection String di Neon
   - `TIMEZONE` = `Europe/Rome`
   - `USER_NAME` = `Mario`
   - `CRON_SECRET` = una password casuale a scelta (es. `jarvis-cron-98234`)
   - `WHATSAPP_VERIFY_TOKEN` = una parola segreta a scelta (es. `jarvis-verifica-2026`)
4. Clicca **Deploy**. Alla fine avrai il tuo URL pubblico fisso, es.:
   `https://jarvis-xxxx.onrender.com`

### 3.4 Sveglia gratuita ogni minuto (cron-job.org)
1. Crea un account gratuito su [cron-job.org](https://cron-job.org) → **Create cronjob**.
2. **URL:** `https://jarvis-xxxx.onrender.com/api/cron/tick?token=LA_TUA_CRON_SECRET`
3. **Schedule:** ogni **1 minuto** (o 5 minuti).
4. Salva: ora Jarvis controlla i promemoria e resta pronto 24/7 anche a PC spento!

---

## Passo 4 — Collega WhatsApp sul tuo Pixel (Meta Cloud API gratis)
1. Vai su [developers.facebook.com](https://developers.facebook.com) → **Le mie app** → **Crea app** → tipo **Altro / Business** → aggiungi il prodotto **WhatsApp**.
2. In **WhatsApp → Configurazione API**:
   - Copia il **Token di accesso** e il **Phone Number ID** e aggiungili su Render come `WHATSAPP_ACCESS_TOKEN` e `WHATSAPP_PHONE_NUMBER_ID`.
   - Aggiungi il tuo numero di cellulare italiano nella lista **"A" (numeri di test autorizzati)** e confermalo col codice su WhatsApp.
   - *(Consiglio: per evitare che il token temporaneo scada dopo 24h, crea un "System User" in Meta Business Settings per un token permanente.)*
   - Salva il **numero di test di Meta** nella rubrica del tuo Pixel come **"Jarvis"**!
3. In **WhatsApp → Configurazione (Webhook)**:
   - **URL di callback:** `https://jarvis-xxxx.onrender.com/webhook/whatsapp`
   - **Token di verifica:** lo stesso valore messo in `WHATSAPP_VERIFY_TOKEN`
   - Clicca **Verifica e salva**, poi clicca **Gestisci** su Webhook fields e attiva **`messages`**.
4. Opzionale ma consigliato: imposta su Render `WHATSAPP_ALLOWED_NUMBERS=39TUONUMERO` così risponde solo a te!

### In auto con il Pixel
Con Android Auto o Bluetooth, ti basterà dire:
> *"Hey Google, manda un messaggio su WhatsApp a Jarvis: ricordami oggi di studiare e stasera di andare in palestra"*

Jarvis ti confermerà gli orari su WhatsApp e ti invierà i promemoria al momento giusto.

---

## Come aggiungere nuove abilità ("le N cose")
1. Crea un file in `jarvis/tools/` (es. `jarvis/tools/meteo.py`) con una funzione `build_meteo_tools(ctx)` che restituisce una lista di funzioni Python tipizzate e documentate.
2. Aggiungi `build_meteo_tools` alla lista `REGISTERED_PLUGINS` in `jarvis/tools/__init__.py`.
3. Fatto: Gemini imparerà automaticamente quando usarla!
